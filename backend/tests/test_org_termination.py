"""S8: closing a group or provider (BR-ORG-01/02, ORG-MANAGE-07/08, ORG-PROVIDER-07/08)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.time import utcnow
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Invitation, OrgKind, OrgStatus, OwnershipTransfer, Role
from app.reservations.models import ReservationAsset
from tests.conftest import login
from tests.test_loans_review import _join, _org, build

PASSWORD = "test-password-123"  # what make_user() sets
REASON = "The club disbanded"


@pytest.fixture
def s(db, make_user):
    s = build(db, make_user)  # the club's pending reservation at the provider
    s["owner"] = make_user(name="Owner")
    _join(db, s["owner"], s["club"], Role.OWNER)
    s["admin"] = make_user(name="Provider Admin")
    _join(db, s["admin"], s["provider"], Role.PROVIDER_ADMIN)
    return s


def _reauth(client, org):
    r = client.post(
        "/api/v1/auth/reauth",
        json={"password": PASSWORD, "action": "org.terminate", "target": str(org.id)},
    )
    assert r.status_code == 204, r.text


def close_group(client, s, *, reauth=True, name=None, reason=REASON):
    if reauth:
        _reauth(client, s["club"])
    return client.post(
        f"/api/v1/orgs/{s['club'].id}/terminate",
        json={"reason": reason, "confirm_name": name if name is not None else s["club"].name},
    )


def close_provider(client, s):
    _reauth(client, s["provider"])
    return client.post(
        f"/api/v1/providers/{s['provider'].id}/terminate",
        json={"reason": "Moving out", "confirm_name": s["provider"].name},
    )


def test_owner_closes_the_club(client, db, make_user, s):
    r = s["r"]
    db.add(
        Invitation(
            organization_id=s["club"].id,
            email="new@kaist.ac.kr",
            role=Role.EDITOR,
            invited_by_id=s["owner"].id,
            created_at=utcnow(),
            expires_at=utcnow() + timedelta(days=7),
        )
    )
    db.add(
        OwnershipTransfer(
            organization_id=s["club"].id,
            from_user_id=s["owner"].id,
            to_user_id=s["applicant"].id,
            created_at=utcnow(),
            expires_at=utcnow() + timedelta(days=7),
        )
    )
    db.flush()
    login(client, s["owner"])
    check = client.get(f"/api/v1/orgs/{s['club'].id}/termination-check").json()
    assert check == {"blocking": [], "will_cancel": [r.number]}

    res = close_group(client, s)
    assert res.status_code == 200, res.text
    assert res.json() == {"cancelled": [r.number]}
    db.refresh(s["club"])
    db.refresh(r)
    assert s["club"].status == OrgStatus.TERMINATED
    assert (s["club"].terminated_by_id, s["club"].termination_reason) == (s["owner"].id, REASON)
    assert r.status == TransactionStatus.CANCELLED
    held = db.scalars(
        select(ReservationAsset).where(
            ReservationAsset.reservation_id == r.id, ReservationAsset.released_at.is_(None)
        )
    ).all()
    assert held == []  # its units are free again
    [event] = db.scalars(
        select(LoanEvent).where(
            LoanEvent.reservation_id == r.id, LoanEvent.kind == LoanEventKind.CANCELLED
        )
    ).all()
    assert REASON in event.comment
    assert db.scalar(select(Invitation.revoked_at)) is not None
    assert db.scalar(select(OwnershipTransfer.closed_at)) is not None
    titles = db.scalars(
        select(Notification.title).where(Notification.user_id == s["applicant"].id)
    ).all()
    assert any("was cancelled because" in t for t in titles)
    assert any("was closed by Owner" in t for t in titles)

    # gone for its members: no access, can't reserve, can't close twice
    assert client.get(f"/api/v1/orgs/{s['club'].id}/reservations").status_code == 404
    assert close_group(client, s, reauth=False).status_code == 404


def test_refused_while_a_loan_is_out(client, db, s):
    s["r"].status = TransactionStatus.ON_LOAN
    db.flush()
    login(client, s["owner"])
    check = client.get(f"/api/v1/orgs/{s['club'].id}/termination-check").json()
    assert check == {"blocking": [s["r"].number], "will_cancel": []}
    res = close_group(client, s)
    assert res.status_code == 409
    assert s["r"].number in res.json()["detail"]
    db.refresh(s["club"])
    assert s["club"].status == OrgStatus.ACTIVE


@pytest.mark.parametrize(
    "status_", [TransactionStatus.PARTIALLY_RETURNED, TransactionStatus.AWAITING_INSPECTION]
)
def test_other_unresolved_states_block_too(client, db, s, status_):
    s["r"].status = status_
    db.flush()
    login(client, s["owner"])
    assert close_group(client, s).status_code == 409


def test_finished_loans_dont_block(client, db, s):
    s["r"].status = TransactionStatus.RETURNED
    db.flush()
    login(client, s["owner"])
    res = close_group(client, s)
    assert res.json() == {"cancelled": []}


def test_needs_reauth_the_name_and_a_reason(client, db, s):
    login(client, s["owner"])
    res = close_group(client, s, reauth=False)
    assert (res.status_code, res.json()["detail"]) == (403, "reauth_required")
    assert close_group(client, s, name="wrong name").status_code == 422
    assert close_group(client, s, reason="   ").status_code == 422
    db.refresh(s["club"])
    assert s["club"].status == OrgStatus.ACTIVE


def test_only_the_owner(client, db, make_user, s):
    admin = make_user()
    _join(db, admin, s["club"], Role.ADMIN)
    login(client, admin)
    assert close_group(client, s).status_code == 403
    login(client, s["applicant"])  # an Editor
    assert close_group(client, s).status_code == 403


def test_personal_organizations_cannot_be_closed_here(client, db, make_user):
    me = make_user()
    personal = _org(db, OrgKind.PERSONAL, "Me")
    _join(db, me, personal, Role.OWNER)
    login(client, me)
    _reauth(client, personal)
    res = client.post(
        f"/api/v1/orgs/{personal.id}/terminate", json={"reason": "x", "confirm_name": "Me"}
    )
    assert res.status_code == 400


def test_provider_admin_closes_the_provider(client, db, s):
    s["provider"].is_public = True
    db.flush()
    login(client, s["admin"])
    check = client.get(f"/api/v1/providers/{s['provider'].id}/termination-check").json()
    assert check["will_cancel"] == [s["r"].number]
    res = close_provider(client, s)
    assert res.status_code == 200, res.text
    db.refresh(s["provider"])
    db.refresh(s["r"])
    assert (s["provider"].status, s["provider"].is_public) == (OrgStatus.TERMINATED, False)
    assert s["r"].status == TransactionStatus.CANCELLED
    # the borrower's person in charge hears about it
    titles = db.scalars(
        select(Notification.title).where(Notification.user_id == s["applicant"].id)
    ).all()
    assert any("was cancelled because" in t for t in titles)


def test_operators_cannot_close_the_provider(client, s):
    login(client, s["operator"])
    assert close_provider(client, s).status_code == 403


def test_provider_with_a_loan_out_stays_open(client, db, s):
    s["r"].status = TransactionStatus.ON_LOAN
    db.flush()
    login(client, s["admin"])
    assert close_provider(client, s).status_code == 409
