"""S5: provider staff management (ORG-ADMIN-03..05, BR-ORG-02, BR-03, AUTH-SESSION-11)."""

import pytest
from sqlalchemy import select

from app.auth.models import AccountState, UserSession
from app.loans.state import TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Membership, Organization, OrgKind, Role
from tests.conftest import login
from tests.test_loans_review import _join, build

PASSWORD = "test-password-123"  # what make_user() sets
ADMIN, OPERATOR = Role.PROVIDER_ADMIN.value, Role.PROVIDER_OPERATOR.value


@pytest.fixture
def provider(db) -> Organization:
    org = Organization(kind=OrgKind.PROVIDER, name="Clubs Union")
    db.add(org)
    db.flush()
    return org


def staff_url(provider, user_id=None):
    base = f"/api/v1/providers/{provider.id}/staff"
    return f"{base}/{user_id}" if user_id else base


def reauth(client, action, target):
    r = client.post(
        "/api/v1/auth/reauth", json={"password": PASSWORD, "action": action, "target": target}
    )
    assert r.status_code == 204, r.text


def add(client, provider, email, role=OPERATOR, *, with_reauth=True):
    if with_reauth:
        reauth(client, "provider.staff.add", f"{provider.id}:{email.strip().lower()}")
    return client.post(staff_url(provider), json={"email": email, "role": role})


def set_role(client, provider, user, role):
    reauth(client, "provider.staff.role", f"{provider.id}:{user.id}")
    return client.patch(staff_url(provider, user.id), json={"role": role})


def remove(client, provider, user):
    reauth(client, "provider.staff.remove", f"{provider.id}:{user.id}")
    return client.delete(staff_url(provider, user.id))


def role_of(db, provider, user):
    return db.scalar(
        select(Membership.role).where(
            Membership.organization_id == provider.id, Membership.user_id == user.id
        )
    )


def live_sessions(db, user):
    db.expire_all()
    return db.scalars(
        select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
    ).all()


@pytest.fixture
def admin(client, db, make_user, provider):
    user = make_user()
    _join(db, user, provider, Role.PROVIDER_ADMIN)
    login(client, user)
    return user


def test_admin_adds_changes_and_removes_staff(client, db, make_user, provider, admin):
    newbie = make_user()
    r = add(client, provider, f"  {newbie.email.upper()} ")
    assert r.status_code == 201, r.text
    assert (r.json()["user_id"], r.json()["role"]) == (newbie.id, OPERATOR)
    assert {m["user_id"] for m in client.get(staff_url(provider)).json()} == {admin.id, newbie.id}

    assert set_role(client, provider, newbie, ADMIN).json()["role"] == ADMIN
    assert role_of(db, provider, newbie) == Role.PROVIDER_ADMIN

    assert remove(client, provider, newbie).status_code == 204
    assert role_of(db, provider, newbie) is None
    titles = db.scalars(select(Notification.title).where(Notification.user_id == newbie.id)).all()
    assert len(titles) == 3  # added, role changed, removed


def test_every_change_needs_reauth(client, db, make_user, provider, admin):
    other = make_user()
    _join(db, other, provider, Role.PROVIDER_OPERATOR)
    stranger = make_user()

    r = add(client, provider, stranger.email, with_reauth=False)
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    r = client.patch(staff_url(provider, other.id), json={"role": ADMIN})
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    r = client.delete(staff_url(provider, other.id))
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    assert role_of(db, provider, stranger) is None
    assert role_of(db, provider, other) == Role.PROVIDER_OPERATOR


def test_a_grant_for_one_person_doesnt_work_for_another(client, db, make_user, provider, admin):
    a, b = make_user(), make_user()
    for u in (a, b):
        _join(db, u, provider, Role.PROVIDER_OPERATOR)
    reauth(client, "provider.staff.remove", f"{provider.id}:{a.id}")
    assert client.delete(staff_url(provider, b.id)).status_code == 403
    assert client.delete(staff_url(provider, a.id)).status_code == 204


def test_unknown_inactive_and_duplicate_emails(client, db, make_user, provider, admin):
    assert add(client, provider, "nobody@kaist.ac.kr").status_code == 404
    gone = make_user()
    gone.account_state = AccountState.WITHDRAWAL_PENDING
    db.flush()
    assert add(client, provider, gone.email).status_code == 404
    r = add(client, provider, admin.email)
    assert r.status_code == 409
    assert "already on the staff" in r.json()["detail"]


def test_other_roles_are_kept(client, db, make_user, provider, admin):
    s = build(db, make_user)  # a club and its applicant
    applicant = s["applicant"]
    assert add(client, provider, applicant.email).status_code == 201
    assert role_of(db, s["club"], applicant) is not None


def test_last_admin_cannot_be_demoted_or_removed(client, db, make_user, provider, admin):
    r = set_role(client, provider, admin, OPERATOR)
    assert r.status_code == 409
    assert "only Provider Admin" in r.json()["detail"]
    assert remove(client, provider, admin).status_code == 409
    assert role_of(db, provider, admin) == Role.PROVIDER_ADMIN

    second = make_user()
    _join(db, second, provider, Role.PROVIDER_ADMIN)
    assert set_role(client, provider, second, OPERATOR).status_code == 200


def test_role_changes_log_the_person_out_everywhere(client, db, make_user, provider, admin):
    other = make_user()
    _join(db, other, provider, Role.PROVIDER_OPERATOR)
    login(client, other)  # gives them a live session
    login(client, admin)
    assert len(live_sessions(db, other)) == 1

    assert set_role(client, provider, other, ADMIN).status_code == 200
    assert live_sessions(db, other) == []
    assert live_sessions(db, admin)  # the admin who made the change stays logged in


def test_operators_can_look_but_not_change(client, db, make_user, provider):
    op = make_user()
    _join(db, op, provider, Role.PROVIDER_OPERATOR)
    login(client, op)
    assert client.get(staff_url(provider)).status_code == 200
    stranger = make_user()
    reauth(client, "provider.staff.add", f"{provider.id}:{stranger.email}")
    r = client.post(staff_url(provider), json={"email": stranger.email, "role": OPERATOR})
    assert r.status_code == 403


def test_outsiders_get_404(client, db, make_user, provider):
    login(client, make_user())
    assert client.get(staff_url(provider)).status_code == 404


def test_borrower_roles_are_rejected(client, db, make_user, provider, admin):
    other = make_user()
    reauth(client, "provider.staff.add", f"{provider.id}:{other.email}")
    r = client.post(staff_url(provider), json={"email": other.email, "role": "owner"})
    assert r.status_code == 422


def test_cannot_remove_the_only_operator_who_may_process_a_reservation(client, db, make_user):
    """BR-03: the admin is a member of the borrowing club, so only the operator may process it."""
    s = build(db, make_user)  # pending reservation of the club; s["operator"] is staff
    admin = make_user()
    _join(db, admin, s["provider"], Role.PROVIDER_ADMIN)
    _join(db, admin, s["club"], Role.EDITOR)  # a party to the club's reservations
    login(client, admin)

    r = remove(client, s["provider"], s["operator"])
    assert r.status_code == 409
    assert s["r"].number in r.json()["detail"]
    assert role_of(db, s["provider"], s["operator"]) == Role.PROVIDER_OPERATOR

    # Once the reservation is finished, removing them is fine
    s["r"].status = TransactionStatus.RETURNED
    db.flush()
    assert remove(client, s["provider"], s["operator"]).status_code == 204
