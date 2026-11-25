import pytest

from app.auth.models import AccountState
from app.notifications.models import Notification
from app.orgs.models import Membership, Organization, OrgApplication, Role
from tests.conftest import login

APPLY = "/api/v1/orgs/applications"
MINE = "/api/v1/orgs/applications/mine"
REVIEW = "/api/v1/admin/applications"


def apply(client, kind="group", name="Climbing Club", description="We climb."):
    return client.post(APPLY, json={"kind": kind, "name": name, "description": description})


@pytest.fixture
def admin(make_user):
    return make_user(is_platform_admin=True)


def submitted_by(client, user, **kw) -> int:
    login(client, user)
    r = apply(client, **kw)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_apply_requires_login(client):
    assert apply(client).status_code == 401


def test_apply_creates_pending_application_with_trimmed_name(client, make_user):
    login(client, make_user())
    r = apply(client, name="  Climbing Club  ")
    assert r.status_code == 201
    body = r.json()
    assert (body["status"], body["name"], body["organization_id"]) == (
        "pending",
        "Climbing Club",
        None,
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "   "},
        {"name": "x" * 51},
        {"description": ""},
        {"description": "   "},
        {"description": "x" * 1001},
        {"kind": "personal"},
        {"kind": "bogus"},
    ],
)
def test_apply_rejects_invalid_input(client, make_user, payload):
    login(client, make_user())
    body = {"kind": "group", "name": "Club", "description": "d"} | payload
    assert client.post(APPLY, json=body).status_code == 422


def test_apply_accepts_boundary_lengths(client, make_user):
    login(client, make_user())
    assert apply(client, name="x" * 50, description="y" * 1000).status_code == 201


def test_same_pending_name_twice_is_rejected(client, make_user):
    login(client, make_user())
    assert apply(client, name="Club").status_code == 201
    assert apply(client, name="club").status_code == 409
    assert apply(client, kind="provider", name="Club").status_code == 201


def test_applicant_sees_only_own_applications(client, make_user):
    submitted_by(client, make_user(), name="Not mine")
    mine = submitted_by(client, make_user(), name="Mine")
    assert [a["id"] for a in client.get(MINE).json()] == [mine]


def test_cancel_own_pending_application_is_idempotent(client, make_user):
    app_id = submitted_by(client, make_user())
    for _ in range(2):
        r = client.post(f"{APPLY}/{app_id}/cancel")
        assert (r.status_code, r.json()["status"]) == (200, "cancelled")


def test_cannot_cancel_someone_elses_application(client, make_user):
    app_id = submitted_by(client, make_user())
    login(client, make_user())
    assert client.post(f"{APPLY}/{app_id}/cancel").status_code == 404


def test_review_queue_is_platform_admin_only(client, make_user):
    submitted_by(client, make_user())
    assert client.get(REVIEW).status_code == 403
    assert client.post(f"{REVIEW}/1/approve").status_code == 403


def test_review_queue_lists_pending_with_applicant_contact(client, make_user, admin):
    applicant = make_user(name="Alice")
    pending = submitted_by(client, applicant, name="Pending")
    cancelled = submitted_by(client, applicant, name="Cancelled")
    client.post(f"{APPLY}/{cancelled}/cancel")
    login(client, admin)
    queue = client.get(REVIEW).json()
    assert [a["id"] for a in queue] == [pending]
    assert queue[0]["applicant"] == {"id": applicant.id, "name": "Alice", "email": applicant.email}
    assert [a["id"] for a in client.get(REVIEW, params={"status": "cancelled"}).json()] == [
        cancelled
    ]


@pytest.mark.parametrize(
    ("kind", "founder_role"), [("group", Role.OWNER), ("provider", Role.PROVIDER_ADMIN)]
)
def test_approve_creates_org_with_applicant_as_founder(
    client, db, make_user, admin, kind, founder_role
):
    applicant = make_user()
    app_id = submitted_by(client, applicant, kind=kind, name="New Org")
    login(client, admin)
    r = client.post(f"{REVIEW}/{app_id}/approve")
    assert r.status_code == 200
    org = db.get(Organization, r.json()["organization_id"])
    assert (org.kind, org.name, org.status, org.is_public) == (kind, "New Org", "active", False)
    membership = db.query(Membership).filter_by(organization_id=org.id).one()
    assert (membership.user_id, membership.role) == (applicant.id, founder_role)
    assert (
        db.query(Notification)
        .filter_by(user_id=applicant.id, event_type="org_application.approved")
        .count()
        == 1
    )

    login(client, applicant)
    assert org.id in [m["org"]["id"] for m in client.get("/api/v1/orgs/mine").json()]


def test_approving_twice_returns_same_org_without_duplicates(client, db, make_user, admin):
    app_id = submitted_by(client, make_user())
    login(client, admin)
    first = client.post(f"{REVIEW}/{app_id}/approve").json()
    second = client.post(f"{REVIEW}/{app_id}/approve").json()
    assert first == second
    assert db.query(Membership).filter_by(organization_id=first["organization_id"]).count() == 1
    assert db.query(Organization).filter_by(name="Climbing Club").count() == 1


def test_reject_records_reason_and_notifies(client, db, make_user, admin):
    applicant = make_user()
    app_id = submitted_by(client, applicant)
    login(client, admin)
    r = client.post(f"{REVIEW}/{app_id}/reject", json={"reason": "  Duplicate club  "})
    assert (r.json()["status"], r.json()["rejection_reason"]) == ("rejected", "Duplicate club")
    assert (
        db.query(Notification)
        .filter_by(user_id=applicant.id, event_type="org_application.rejected")
        .count()
        == 1
    )
    login(client, applicant)
    assert client.get(MINE).json()[0]["rejection_reason"] == "Duplicate club"


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_reject_requires_valid_reason(client, make_user, admin, reason):
    app_id = submitted_by(client, make_user())
    login(client, admin)
    assert client.post(f"{REVIEW}/{app_id}/reject", json={"reason": reason}).status_code == 422


def test_decided_applications_cannot_change(client, make_user, admin):
    approved = submitted_by(client, make_user(), name="A")
    cancelled = submitted_by(client, make_user(), name="B")
    client.post(f"{APPLY}/{cancelled}/cancel")
    login(client, admin)
    client.post(f"{REVIEW}/{approved}/approve")
    assert client.post(f"{REVIEW}/{approved}/reject", json={"reason": "no"}).status_code == 409
    assert client.post(f"{REVIEW}/{cancelled}/approve").status_code == 409


def test_applicant_cannot_cancel_after_approval(client, make_user, admin):
    applicant = make_user()
    app_id = submitted_by(client, applicant)
    login(client, admin)
    client.post(f"{REVIEW}/{app_id}/approve")
    login(client, applicant)
    assert client.post(f"{APPLY}/{app_id}/cancel").status_code == 409


def test_cannot_approve_when_applicant_is_no_longer_active(client, db, make_user, admin):
    applicant = make_user()
    app_id = submitted_by(client, applicant)
    applicant.account_state = AccountState.WITHDRAWAL_PENDING
    db.flush()
    login(client, admin)
    assert client.post(f"{REVIEW}/{app_id}/approve").status_code == 409
    assert db.get(OrgApplication, app_id).organization_id is None


def test_unknown_application_is_404(client, admin):
    login(client, admin)
    assert client.post(f"{REVIEW}/999999/approve").status_code == 404
