import pytest

from app.auth.models import AccountState, UserSession
from app.notifications.models import Notification
from app.orgs.models import ApplicationStatus, Membership, Organization, OrgApplication, Role
from app.orgs.service import cancel_pending_applications
from tests.conftest import login

APPLY = "/api/v1/orgs/applications"
MINE = "/api/v1/orgs/applications/mine"
REVIEW = "/api/v1/admin/applications"


@pytest.fixture
def admin(make_user):
    return make_user(is_platform_admin=True)


def submitted_by(client, user, kind="group", name="Climbing Club") -> int:
    login(client, user)
    r = client.post(APPLY, json={"kind": kind, "name": name, "description": "We climb."})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_name_is_trimmed_and_blank_name_rejected(client, make_user):
    login(client, make_user())
    blank = client.post(APPLY, json={"kind": "group", "name": "   ", "description": "d"})
    assert blank.status_code == 422
    r = client.post(APPLY, json={"kind": "group", "name": "  Club  ", "description": "d"})
    assert r.json()["name"] == "Club"


def test_same_pending_name_twice_is_rejected(client, make_user):
    submitted_by(client, make_user(), name="Club")
    r = client.post(APPLY, json={"kind": "group", "name": "club", "description": "d"})
    assert r.status_code == 409


def test_applications_visible_only_to_applicant(client, make_user):
    others = submitted_by(client, make_user(), name="Not mine")
    mine = submitted_by(client, make_user(), name="Mine")
    assert [a["id"] for a in client.get(MINE).json()] == [mine]
    assert client.post(f"{APPLY}/{others}/cancel").status_code == 404


def test_review_is_platform_admin_only(client, make_user):
    app_id = submitted_by(client, make_user())
    assert client.get(REVIEW).status_code == 403
    assert client.post(f"{REVIEW}/{app_id}/approve").status_code == 403


@pytest.mark.parametrize(
    ("kind", "founder_role"), [("group", Role.OWNER), ("provider", Role.PROVIDER_ADMIN)]
)
def test_approve_creates_org_with_applicant_as_founder(
    client, db, make_user, admin, kind, founder_role
):
    applicant = make_user()
    app_id = submitted_by(client, applicant, kind=kind)
    login(client, admin)
    org_id = client.post(f"{REVIEW}/{app_id}/approve").json()["organization_id"]
    assert db.get(Organization, org_id).kind == kind
    membership = db.query(Membership).filter_by(organization_id=org_id).one()
    assert (membership.user_id, membership.role) == (applicant.id, founder_role)
    notified = db.query(Notification).filter_by(
        user_id=applicant.id, event_type="org_application.approved"
    )
    assert notified.count() == 1


def test_approving_provider_revokes_applicant_sessions(client, db, make_user, admin):
    applicant = make_user()
    app_id = submitted_by(client, applicant, kind="provider")
    login(client, admin)
    client.post(f"{REVIEW}/{app_id}/approve")
    sessions = db.query(UserSession).filter_by(user_id=applicant.id).all()
    assert sessions and all(s.revoked_at is not None for s in sessions)


def test_approving_twice_creates_no_duplicates(client, db, make_user, admin):
    app_id = submitted_by(client, make_user())
    login(client, admin)
    first = client.post(f"{REVIEW}/{app_id}/approve").json()
    assert client.post(f"{REVIEW}/{app_id}/approve").json() == first
    assert db.query(Membership).filter_by(organization_id=first["organization_id"]).count() == 1


def test_reject_records_reason_and_notifies(client, db, make_user, admin):
    applicant = make_user()
    app_id = submitted_by(client, applicant)
    login(client, admin)
    client.post(f"{REVIEW}/{app_id}/reject", json={"reason": "Duplicate club"})
    login(client, applicant)
    assert client.get(MINE).json()[0]["rejection_reason"] == "Duplicate club"
    notified = db.query(Notification).filter_by(
        user_id=applicant.id, event_type="org_application.rejected"
    )
    assert notified.count() == 1


def test_decided_applications_cannot_change(client, make_user, admin):
    applicant = make_user()
    approved = submitted_by(client, applicant, name="A")
    cancelled = submitted_by(client, applicant, name="B")
    client.post(f"{APPLY}/{cancelled}/cancel")
    login(client, admin)
    client.post(f"{REVIEW}/{approved}/approve")
    assert client.post(f"{REVIEW}/{approved}/reject", json={"reason": "no"}).status_code == 409
    assert client.post(f"{REVIEW}/{cancelled}/approve").status_code == 409
    login(client, applicant)
    assert client.post(f"{APPLY}/{approved}/cancel").status_code == 409


def test_inactive_applicant_cannot_be_reviewed(client, db, make_user, admin):
    applicant = make_user()
    app_id = submitted_by(client, applicant)
    applicant.account_state = AccountState.WITHDRAWAL_PENDING
    db.flush()
    login(client, admin)
    assert client.post(f"{REVIEW}/{app_id}/approve").status_code == 409
    assert client.post(f"{REVIEW}/{app_id}/reject", json={"reason": "no"}).status_code == 409


def test_withdrawal_cancels_pending_applications(client, db, make_user):
    applicant = make_user()
    app_id = submitted_by(client, applicant)
    cancel_pending_applications(db, applicant.id)
    db.expire_all()
    assert db.get(OrgApplication, app_id).status == ApplicationStatus.CANCELLED
