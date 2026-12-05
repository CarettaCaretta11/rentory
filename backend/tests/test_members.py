"""S3: invitations and member management (ORG-MEMBER-01..04/06/09, BR-ORG-03, BR-ACCESS-01)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.auth.models import AccountState
from app.core.time import utcnow
from app.loans.models import LoanEvent, LoanEventKind
from app.notifications.models import EmailOutbox, Notification
from app.orgs import members
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from tests.conftest import login
from tests.test_loans_review import _join, build

PASSWORD = "test-password-123"  # what make_user() sets
ADMIN, EDITOR, VIEWER = Role.ADMIN.value, Role.EDITOR.value, Role.VIEWER.value


@pytest.fixture
def club(db) -> Organization:
    org = Organization(kind=OrgKind.GROUP, name="Hiking Club")
    db.add(org)
    db.flush()
    return org


@pytest.fixture
def owner(db, make_user, club):
    user = make_user(name="Owner")
    _join(db, user, club, Role.OWNER)
    return user


def invite(client, org, email, role=EDITOR):
    return client.post(f"/api/v1/orgs/{org.id}/invitations", json={"email": email, "role": role})


def mine(client):
    return client.get("/api/v1/orgs/invitations/mine").json()


def accept(client, invitation_id):
    return client.post(f"/api/v1/orgs/invitations/{invitation_id}/accept")


def reauth(client, action, target):
    r = client.post(
        "/api/v1/auth/reauth", json={"password": PASSWORD, "action": action, "target": target}
    )
    assert r.status_code == 204, r.text


def set_role(client, org, user, role, *, with_reauth=True):
    if with_reauth:
        reauth(client, "org.member.role", f"{org.id}:{user.id}")
    return client.patch(f"/api/v1/orgs/{org.id}/members/{user.id}", json={"role": role})


def remove(client, org, user, *, with_reauth=True):
    if with_reauth:
        reauth(client, "org.member.remove", f"{org.id}:{user.id}")
    return client.delete(f"/api/v1/orgs/{org.id}/members/{user.id}")


def role_of(db, org, user):
    db.expire_all()
    return db.scalar(
        select(Membership.role).where(
            Membership.organization_id == org.id, Membership.user_id == user.id
        )
    )


def advance(monkeypatch, by: timedelta):
    later = utcnow() + by
    monkeypatch.setattr(members, "utcnow", lambda: later)


def test_invitee_accepts_explicitly_and_once(client, db, make_user, club, owner):
    invitee = make_user()
    login(client, owner)
    r = invite(client, club, f"  {invitee.email.upper()} ")
    assert r.status_code == 201, r.text
    assert db.scalar(select(EmailOutbox.to_email).where(EmailOutbox.to_email == invitee.email))

    login(client, invitee)
    (pending,) = mine(client)
    assert (pending["org"]["name"], pending["role"], pending["invited_by"]) == (
        "Hiking Club",
        EDITOR,
        "Owner",
    )
    assert role_of(db, club, invitee) is None  # seeing it joins nothing

    assert accept(client, pending["id"]).json()["role"] == EDITOR
    assert accept(client, pending["id"]).status_code == 200  # again: no change
    assert role_of(db, club, invitee) == Role.EDITOR
    assert mine(client) == []
    assert db.scalar(
        select(Notification.id).where(
            Notification.user_id == owner.id, Notification.title.contains("joined")
        )
    )


def test_invitee_can_decline(client, db, make_user, club, owner):
    invitee = make_user()
    login(client, owner)
    invitation_id = invite(client, club, invitee.email).json()["id"]
    login(client, invitee)
    assert client.post(f"/api/v1/orgs/invitations/{invitation_id}/decline").status_code == 204
    assert mine(client) == []
    assert accept(client, invitation_id).status_code == 409


def test_only_the_invited_email_can_accept(client, db, make_user, club, owner):
    invitee, other = make_user(), make_user()
    login(client, owner)
    invitation_id = invite(client, club, invitee.email).json()["id"]
    login(client, other)
    assert mine(client) == []
    assert accept(client, invitation_id).status_code == 404
    assert role_of(db, club, other) is None


def test_admin_invites_editors_and_viewers_only_the_owner_invites_admins(
    client, db, make_user, club, owner
):
    admin = make_user()
    _join(db, admin, club, Role.ADMIN)
    login(client, admin)
    assert invite(client, club, "a@kaist.ac.kr", VIEWER).status_code == 201
    assert invite(client, club, "b@kaist.ac.kr", ADMIN).status_code == 403
    assert invite(client, club, "c@kaist.ac.kr", "owner").status_code == 422
    login(client, owner)
    admin_invite = invite(client, club, "b@kaist.ac.kr", ADMIN).json()["id"]

    # Nor cancel it, directly or by sending a different invitation to the same address
    login(client, admin)
    cancel = f"/api/v1/orgs/{club.id}/invitations/{admin_invite}/cancel"
    assert client.post(cancel).status_code == 403
    assert invite(client, club, "b@kaist.ac.kr", VIEWER).status_code == 403
    assert [i["role"] for i in client.get(f"/api/v1/orgs/{club.id}/invitations").json()] == [
        ADMIN,
        VIEWER,
    ]


@pytest.mark.parametrize("role", [Role.EDITOR, Role.VIEWER])
def test_editors_and_viewers_cannot_manage_members(client, db, make_user, club, owner, role):
    user = make_user()
    _join(db, user, club, role)
    login(client, user)
    assert client.get(f"/api/v1/orgs/{club.id}/members").status_code == 403
    assert invite(client, club, "x@kaist.ac.kr").status_code == 403


def test_invitation_rules(client, db, make_user, club, owner):
    member = make_user()
    _join(db, member, club, Role.VIEWER)
    login(client, owner)
    assert invite(client, club, member.email).status_code == 409  # already a member
    assert invite(client, club, "someone@gmail.com").status_code == 400  # not KAIST

    personal = db.scalar(
        select(Membership.organization_id)
        .join(Organization, Organization.id == Membership.organization_id)
        .where(Membership.user_id == owner.id, Organization.kind == OrgKind.PERSONAL)
    )
    r = client.post(
        f"/api/v1/orgs/{personal}/invitations", json={"email": "x@kaist.ac.kr", "role": EDITOR}
    )
    assert r.status_code == 400


def test_reissue_limits_and_replacement(client, db, make_user, club, owner, monkeypatch):
    invitee = make_user()
    login(client, owner)
    first = invite(client, club, invitee.email).json()["id"]
    assert invite(client, club, invitee.email).status_code == 429  # within 60 s

    advance(monkeypatch, timedelta(seconds=61))
    second = invite(client, club, invitee.email, VIEWER).json()["id"]
    advance(monkeypatch, timedelta(seconds=122))
    assert invite(client, club, invitee.email).status_code == 201
    advance(monkeypatch, timedelta(seconds=183))
    assert invite(client, club, invitee.email).status_code == 429  # 3 per hour

    login(client, invitee)
    assert [i["role"] for i in mine(client)] == [EDITOR]  # only the newest is pending
    assert accept(client, first).status_code == 409
    assert accept(client, second).status_code == 409


def test_acceptance_rechecks_everything(client, db, make_user, club, owner, monkeypatch):
    admin, invitee = make_user(), make_user()
    _join(db, admin, club, Role.ADMIN)
    login(client, admin)
    invitation_id = invite(client, club, invitee.email).json()["id"]

    login(client, invitee)
    advance(monkeypatch, timedelta(days=7, seconds=1))
    assert accept(client, invitation_id).status_code == 409  # expired
    monkeypatch.undo()

    # The inviter lost the right to invite Editors
    db.scalar(
        select(Membership).where(
            Membership.user_id == admin.id, Membership.organization_id == club.id
        )
    ).role = Role.VIEWER
    db.flush()
    assert accept(client, invitation_id).status_code == 409
    assert role_of(db, club, invitee) is None


def test_cancelled_and_terminated_invitations_cannot_be_accepted(
    client, db, make_user, club, owner
):
    a, b = make_user(), make_user()
    login(client, owner)
    cancelled = invite(client, club, a.email).json()["id"]
    assert client.post(f"/api/v1/orgs/{club.id}/invitations/{cancelled}/cancel").status_code == 204
    assert client.get(f"/api/v1/orgs/{club.id}/invitations").json() == []
    pending = invite(client, club, b.email).json()["id"]

    login(client, a)
    assert accept(client, cancelled).status_code == 409

    club.status = OrgStatus.TERMINATED
    db.flush()
    login(client, b)
    assert mine(client) == []
    assert accept(client, pending).status_code == 409


def test_operator_cannot_join_if_nobody_else_could_process_the_clubs_reservations(
    client, db, make_user
):
    """BR-03: joining would make the provider's only operator a party to the club's booking."""
    s = build(db, make_user)
    owner = make_user()
    _join(db, owner, s["club"], Role.OWNER)
    login(client, owner)
    invitation_id = invite(client, s["club"], s["operator"].email).json()["id"]

    login(client, s["operator"])
    r = accept(client, invitation_id)
    assert r.status_code == 409
    assert s["r"].number in r.json()["detail"]

    leaving = make_user(account_state=AccountState.WITHDRAWAL_PENDING)
    _join(db, leaving, s["provider"], Role.PROVIDER_OPERATOR)
    assert accept(client, invitation_id).status_code == 409  # can't log in to process it

    other = make_user()
    _join(db, other, s["provider"], Role.PROVIDER_OPERATOR)
    assert accept(client, invitation_id).status_code == 200


def test_role_changes_and_removal_need_reauth_and_follow_the_role_scope(
    client, db, make_user, club, owner
):
    admin, other_admin, editor = make_user(), make_user(), make_user()
    _join(db, admin, club, Role.ADMIN)
    _join(db, other_admin, club, Role.ADMIN)
    _join(db, editor, club, Role.EDITOR)

    login(client, admin)
    r = set_role(client, club, editor, VIEWER, with_reauth=False)
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    assert remove(client, club, editor, with_reauth=False).status_code == 403
    assert set_role(client, club, editor, VIEWER).json()["role"] == VIEWER
    assert set_role(client, club, editor, ADMIN).status_code == 403  # Admins can't make Admins
    assert set_role(client, club, other_admin, EDITOR).status_code == 403
    assert remove(client, club, other_admin).status_code == 403
    assert remove(client, club, owner).status_code == 403
    assert set_role(client, club, admin, EDITOR).status_code == 403  # not their own

    login(client, owner)
    assert set_role(client, club, other_admin, EDITOR).json()["role"] == EDITOR
    assert remove(client, club, admin).status_code == 204
    assert role_of(db, club, admin) is None

    login(client, admin)  # the removed Admin loses access right away (ORG-MEMBER-06)
    assert client.get(f"/api/v1/orgs/{club.id}/members").status_code == 404


@pytest.mark.parametrize("change", ["viewer", "remove"])
def test_open_reservations_pass_to_the_owner(client, db, make_user, change):
    """BR-ORG-02 / ORG-MEMBER-08: recorded and the Owner is told."""
    s = build(db, make_user)  # the applicant (an Editor) is in charge of a pending reservation
    owner = make_user(name="Club Owner")
    _join(db, owner, s["club"], Role.OWNER)
    login(client, owner)

    if change == "viewer":
        assert set_role(client, s["club"], s["applicant"], VIEWER).status_code == 200
    else:
        assert remove(client, s["club"], s["applicant"]).status_code == 204

    db.expire_all()
    assert s["r"].person_in_charge_id == owner.id
    event = db.scalar(select(LoanEvent).where(LoanEvent.reservation_id == s["r"].id))
    assert (event.kind, event.actor_id) == (LoanEventKind.PERSON_IN_CHARGE_CHANGED, owner.id)
    assert "Applicant → Club Owner" in event.comment
    assert db.scalar(
        select(Notification.id).where(
            Notification.user_id == owner.id, Notification.title.contains(s["r"].number)
        )
    )
