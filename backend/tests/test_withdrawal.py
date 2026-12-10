"""D9: deleting your own account (AUTH-USER-15..20, BR-ACCOUNT-02)."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.auth.models import AccountState, User, UserSession
from app.auth.service import withdrawal_expired
from app.auth.withdrawal import GRACE
from app.core.time import utcnow
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import TransactionStatus
from app.notifications.models import EmailOutbox
from app.orgs.models import (
    ApplicationStatus,
    Membership,
    OrgApplication,
    OrgKind,
    OwnershipTransfer,
    Role,
)
from app.orgs.service import get_personal_org
from app.reservations.models import Reservation, ReservationAsset
from tests.conftest import login
from tests.test_loans_review import _join, build

API = "/api/v1/auth"
PASSWORD = "test-password-123"  # what make_user() sets


@pytest.fixture
def s(db, make_user):
    """build(): a provider with one operator, a club, and the club's pending reservation, whose
    person in charge is `applicant` (an Editor). Here the club also gets an Owner and the
    provider a second operator, so `applicant` and `operator` are free to leave."""
    s = build(db, make_user)
    s["owner"] = make_user(name="Owner")
    _join(db, s["owner"], s["club"], Role.OWNER)
    s["operator2"] = make_user(name="Op 2")
    _join(db, s["operator2"], s["provider"], Role.PROVIDER_OPERATOR)
    return s


def personal_reservation(db, s, user, status):
    """A reservation of `user`'s personal organization at the same provider."""
    src = s["r"]
    skip = {"id", "number", "idempotency_key", "borrower_org_id", "applicant_id"}
    skip |= {"person_in_charge_id", "status", "created_at", "updated_at"}
    values = {
        c.key: getattr(src, c.key) for c in Reservation.__table__.columns if c.key not in skip
    }
    r = Reservation(
        **values,
        number=f"R-2026-{uuid4().hex[:6]}",
        idempotency_key=uuid4().hex,
        borrower_org_id=get_personal_org(db, user.id).id,
        applicant_id=user.id,
        person_in_charge_id=user.id,
        status=status,
    )
    db.add(r)
    db.flush()
    return r


def delete_account(client, user, *, reauth=True):
    if reauth:
        r = client.post(
            f"{API}/reauth",
            json={"password": PASSWORD, "action": "auth.withdrawal", "target": str(user.id)},
        )
        assert r.status_code == 204, r.text
    return client.post(f"{API}/withdrawal")


def password_login(client, user):
    return client.post(f"{API}/login", json={"email": user.email, "password": PASSWORD})


def make_pending(db, user, *, left=timedelta(hours=1)):
    user.account_state = AccountState.WITHDRAWAL_PENDING
    user.withdrawal_deadline = utcnow() + left
    db.flush()


def emails_to(db, user):
    return list(db.scalars(select(EmailOutbox.subject).where(EmailOutbox.to_email == user.email)))


# --- Before the request (AUTH-USER-15/16) ------------------------------------------------------


def test_check_shows_what_will_happen(client, db, s):
    user = s["applicant"]
    mine = personal_reservation(db, s, user, TransactionStatus.CONFIRMED)
    login(client, user)
    body = client.get(f"{API}/withdrawal").json()
    assert body == {
        "blockers": [],
        "will_cancel": [mine.number],
        "will_leave": [s["club"].name],
        "grace_hours": 720,
    }


def test_needs_reauth(client, db, s):
    user = s["applicant"]
    login(client, user)
    r = delete_account(client, user, reauth=False)
    assert r.status_code == 403 and r.json()["detail"] == "reauth_required"
    assert user.account_state == AccountState.ACTIVE


@pytest.mark.parametrize(
    "status",
    [
        TransactionStatus.ON_LOAN,
        TransactionStatus.PARTIALLY_RETURNED,
        TransactionStatus.AWAITING_INSPECTION,
    ],
)
def test_blocked_while_personal_items_are_out(client, db, s, status):
    user = s["applicant"]
    mine = personal_reservation(db, s, user, status)
    login(client, user)
    assert mine.number in client.get(f"{API}/withdrawal").json()["blockers"][0]
    r = delete_account(client, user)
    assert r.status_code == 409 and mine.number in r.json()["detail"]
    assert user.account_state == AccountState.ACTIVE
    assert client.get(f"{API}/me").status_code == 200  # still logged in


def test_blocked_for_the_owner_of_a_club(client, db, s):
    login(client, s["owner"])
    r = delete_account(client, s["owner"])
    assert r.status_code == 409 and "You own Hiking Club" in r.json()["detail"]


def test_blocked_for_the_only_provider_admin(client, db, s, make_user):
    admin = make_user(name="Admin")
    _join(db, admin, s["provider"], Role.PROVIDER_ADMIN)
    login(client, admin)
    r = delete_account(client, admin)
    assert r.status_code == 409 and "only Provider Admin of Clubs Union" in r.json()["detail"]

    second = make_user(name="Admin 2")
    _join(db, second, s["provider"], Role.PROVIDER_ADMIN)
    assert delete_account(client, admin).status_code == 204


def test_blocked_for_the_last_operator_who_can_process_an_open_reservation(client, db, s):
    db.delete(
        db.scalar(
            select(Membership).where(
                Membership.user_id == s["operator2"].id,
                Membership.organization_id == s["provider"].id,
            )
        )
    )  # `operator` is the only staff again, and the club's reservation is still pending
    db.flush()
    login(client, s["operator"])
    r = delete_account(client, s["operator"])
    assert r.status_code == 409 and s["r"].number in r.json()["detail"]


def test_blocked_for_the_only_platform_admin(client, db, make_user):
    admin = make_user(is_platform_admin=True)
    login(client, admin)
    r = delete_account(client, admin)
    assert r.status_code == 409 and "only Platform Admin" in r.json()["detail"]

    make_user(is_platform_admin=True)
    assert delete_account(client, admin).status_code == 204
    assert admin.is_platform_admin is False


def test_a_refused_request_keeps_the_reauth_grant(client, db, s):
    user = s["applicant"]
    mine = personal_reservation(db, s, user, TransactionStatus.ON_LOAN)
    login(client, user)
    assert delete_account(client, user).status_code == 409
    mine.status = TransactionStatus.RETURNED
    db.flush()
    assert delete_account(client, user, reauth=False).status_code == 204


# --- Accepting the request (AUTH-USER-17) ------------------------------------------------------


def test_accepted_request(client, db, s, make_user):
    user = s["applicant"]
    mine = personal_reservation(db, s, user, TransactionStatus.CONFIRMED)
    held = ReservationAsset(
        reservation_id=mine.id,
        asset_id=db.scalar(select(ReservationAsset.asset_id)),
        blocked_from=mine.start_at + timedelta(days=30),
        blocked_until=mine.end_at + timedelta(days=30),
    )
    application = OrgApplication(
        kind=OrgKind.GROUP, name="Chess Club", description="Chess.", applicant_id=user.id
    )
    offer = OwnershipTransfer(
        organization_id=s["club"].id,
        from_user_id=s["owner"].id,
        to_user_id=user.id,
        created_at=utcnow(),
        expires_at=utcnow() + timedelta(days=7),
    )
    db.add_all([held, application, offer])
    db.flush()
    other_device = UserSession(
        token_hash=uuid4().hex,
        user_id=user.id,
        created_at=utcnow(),
        last_active_at=utcnow(),
        expires_at=utcnow() + timedelta(hours=12),
    )
    db.add(other_device)
    db.flush()

    login(client, user)
    before = utcnow()
    assert delete_account(client, user).status_code == 204

    assert user.account_state == AccountState.WITHDRAWAL_PENDING
    assert before + GRACE <= user.withdrawal_deadline <= utcnow() + GRACE
    # Personal reservation before pickup: cancelled, its unit is free again, with a history line.
    assert mine.status == TransactionStatus.CANCELLED
    db.refresh(held)
    assert held.released_at is not None
    event = db.scalar(select(LoanEvent).where(LoanEvent.reservation_id == mine.id))
    assert event.kind == LoanEventKind.CANCELLED and event.actor_id == user.id
    # The club: membership gone, its reservation stays and the Owner is now in charge.
    assert db.scalar(select(Membership).where(Membership.user_id == user.id)).organization_id == (
        get_personal_org(db, user.id).id
    )
    assert s["r"].status == TransactionStatus.PENDING_APPROVAL
    assert s["r"].person_in_charge_id == s["owner"].id
    db.refresh(application)
    db.refresh(offer)
    assert application.status == ApplicationStatus.CANCELLED
    assert offer.closed_at is not None
    # Logged out everywhere, and told by email.
    db.refresh(other_device)
    assert other_device.revoked_at is not None
    assert client.get(f"{API}/me").status_code == 401
    assert emails_to(db, user) == ["[Rentory] Your account is scheduled for deletion"]


def test_operator_leaves_the_provider(client, db, s):
    login(client, s["operator"])
    assert delete_account(client, s["operator"]).status_code == 204
    staff = db.scalars(
        select(Membership.user_id).where(Membership.organization_id == s["provider"].id)
    ).all()
    assert staff == [s["operator2"].id]


# --- Withdrawal pending (AUTH-USER-18) ---------------------------------------------------------


def test_pending_account_logs_in_to_a_restricted_session(client, db, make_user):
    user = make_user()
    make_pending(db, user)
    assert password_login(client, user).status_code == 200

    me = client.get(f"{API}/me")
    assert me.status_code == 200
    assert me.json()["account_state"] == "withdrawal_pending"
    assert me.json()["withdrawal_deadline"] is not None
    for path in (
        f"{API}/sessions",
        f"{API}/withdrawal",
        "/api/v1/notifications",
        "/api/v1/orgs/mine",
    ):
        assert client.get(path).status_code == 401, path
    assert client.patch(f"{API}/me", json={"name": "New name"}).status_code == 401
    assert client.post(f"{API}/withdrawal").status_code == 401

    assert client.post(f"{API}/logout").status_code == 204
    assert client.get(f"{API}/me").status_code == 401


def test_active_account_reports_its_state(client, make_user):
    login(client, make_user())
    me = client.get(f"{API}/me").json()
    assert me["account_state"] == "active" and me["withdrawal_deadline"] is None


# --- Keeping the account (AUTH-USER-19) --------------------------------------------------------


def test_cancel_restores_only_the_account(client, db, s):
    user = s["applicant"]
    login(client, user)
    assert delete_account(client, user).status_code == 204
    assert password_login(client, user).status_code == 200
    old = db.scalar(
        select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
    )

    r = client.post(f"{API}/withdrawal/cancel")
    assert r.status_code == 200 and r.json()["account_state"] == "active"
    assert user.account_state == AccountState.ACTIVE and user.withdrawal_deadline is None
    db.refresh(old)
    assert old.revoked_at is not None  # a new session was issued (AUTH-USER-19)
    assert len(client.get(f"{API}/sessions").json()) == 1
    # Not restored: the club membership, and being in charge of its reservation.
    orgs = db.scalars(select(Membership.organization_id).where(Membership.user_id == user.id))
    assert orgs.all() == [get_personal_org(db, user.id).id]
    assert s["r"].person_in_charge_id == s["owner"].id
    assert emails_to(db, user)[-1] == "[Rentory] Your account was restored"


def test_active_account_cannot_cancel(client, make_user):
    login(client, make_user())
    assert client.post(f"{API}/withdrawal/cancel").status_code == 409


# --- From the deadline on (AUTH-USER-20) -------------------------------------------------------


def test_deadline_is_excluded(make_user):
    user = make_user()
    now = utcnow()
    user.account_state, user.withdrawal_deadline = AccountState.WITHDRAWAL_PENDING, now
    assert withdrawal_expired(user, now - timedelta(seconds=1)) is False
    assert withdrawal_expired(user, now) is True


def test_after_the_deadline_nothing_works(client, db, make_user):
    user = make_user()
    make_pending(db, user)
    assert password_login(client, user).status_code == 200  # a session from before the deadline

    user.withdrawal_deadline = utcnow() - timedelta(seconds=1)
    db.flush()
    assert client.get(f"{API}/me").status_code == 401
    assert client.post(f"{API}/withdrawal/cancel").status_code == 401

    assert password_login(client, user).status_code == 401
    assert db.get(User, user.id).account_state == AccountState.DELETION_IN_PROGRESS
    assert client.post(f"{API}/password-reset", json={"email": user.email}).status_code == 202
    assert emails_to(db, user) == []


def test_password_reset_still_works_while_pending(client, db, make_user):
    user = make_user()
    make_pending(db, user)
    assert client.post(f"{API}/password-reset", json={"email": user.email}).status_code == 202
    assert emails_to(db, user) == ["[Rentory] Reset your password"]
