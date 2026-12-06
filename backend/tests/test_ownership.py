"""S7: ownership transfer (ORG-MEMBER-05)."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.time import utcnow
from app.notifications.models import Notification
from app.orgs import ownership
from app.orgs.models import Membership, Organization, OrgKind, Role
from tests.conftest import login
from tests.test_loans_review import _join
from tests.test_members import reauth, remove, role_of, set_role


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


@pytest.fixture
def member(db, make_user, club):
    user = make_user(name="Member")
    _join(db, user, club, Role.EDITOR)
    return user


def offer(client, org, user, *, with_reauth=True):
    if with_reauth:
        reauth(client, "org.owner.transfer", f"{org.id}:{user.id}")
    return client.post(f"/api/v1/orgs/{org.id}/ownership-transfer", json={"user_id": user.id})


def offers(client):
    return client.get("/api/v1/orgs/ownership-transfers/mine").json()


def accept(client, transfer_id, *, with_reauth=True):
    if with_reauth:
        reauth(client, "org.owner.accept", str(transfer_id))
    return client.post(f"/api/v1/orgs/ownership-transfers/{transfer_id}/accept")


def notified(db, user, text):
    return db.scalar(
        select(Notification.id).where(
            Notification.user_id == user.id, Notification.title.contains(text)
        )
    )


def test_member_accepts_and_the_owner_becomes_an_admin(client, db, owner, member, club):
    login(client, owner)
    r = offer(client, club, member, with_reauth=False)
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    r = offer(client, club, member)
    assert r.status_code == 201, r.text
    assert client.get(f"/api/v1/orgs/{club.id}/ownership-transfer").json()["to_name"] == "Member"

    login(client, member)
    (pending,) = offers(client)
    assert (pending["org"]["name"], pending["from_name"]) == ("Hiking Club", "Owner")
    assert notified(db, member, "wants to make you the Owner")
    assert role_of(db, club, member) == Role.EDITOR  # nothing changes until accepted

    assert accept(client, pending["id"], with_reauth=False).status_code == 403
    assert accept(client, pending["id"]).json()["role"] == "owner"
    assert (role_of(db, club, member), role_of(db, club, owner)) == (Role.OWNER, Role.ADMIN)
    assert notified(db, owner, "is now the Owner")
    assert offers(client) == []
    assert accept(client, pending["id"]).status_code == 409

    # The new Owner manages the previous one, not the other way round
    login(client, owner)
    assert remove(client, club, member).status_code == 403
    assert client.get(f"/api/v1/orgs/{club.id}/ownership-transfer").json() is None
    login(client, member)
    assert set_role(client, club, owner, "editor").json()["role"] == "editor"


def test_only_the_owner_offers_and_only_to_a_member(client, db, make_user, owner, member, club):
    admin, outsider = make_user(), make_user()
    _join(db, admin, club, Role.ADMIN)
    login(client, admin)
    r = offer(client, club, member)
    assert (r.status_code, r.json()["detail"]) == (403, "Only the Owner can transfer ownership.")

    login(client, owner)
    assert offer(client, club, outsider).status_code == 404
    assert offer(client, club, owner).status_code == 400

    transfer_id = offer(client, club, member).json()["id"]
    for someone_else in (outsider, admin):
        login(client, someone_else)
        assert accept(client, transfer_id).status_code == 404
    assert client.post(f"/api/v1/orgs/{club.id}/ownership-transfer/cancel").status_code == 403


def test_a_new_offer_replaces_the_pending_one(client, db, make_user, owner, member, club):
    other = make_user()
    _join(db, other, club, Role.VIEWER)
    login(client, owner)
    first = offer(client, club, member).json()["id"]
    second = offer(client, club, other).json()["id"]

    login(client, member)
    assert offers(client) == []
    assert accept(client, first).status_code == 409
    login(client, other)
    assert accept(client, second).json()["role"] == "owner"


def test_declined_cancelled_and_expired_offers_cannot_be_accepted(
    client, db, owner, member, club, monkeypatch
):
    login(client, owner)
    declined = offer(client, club, member).json()["id"]
    login(client, member)
    r = client.post(f"/api/v1/orgs/ownership-transfers/{declined}/decline")
    assert r.status_code == 204
    assert notified(db, owner, "declined")
    assert accept(client, declined).status_code == 409

    login(client, owner)
    cancelled = offer(client, club, member).json()["id"]
    assert client.post(f"/api/v1/orgs/{club.id}/ownership-transfer/cancel").status_code == 204
    login(client, member)
    assert accept(client, cancelled).status_code == 409

    login(client, owner)
    expired = offer(client, club, member).json()["id"]
    login(client, member)
    later = utcnow() + timedelta(days=7, seconds=1)
    monkeypatch.setattr(ownership, "utcnow", lambda: later)
    assert offers(client) == []
    assert accept(client, expired).status_code == 409
    assert role_of(db, club, member) == Role.EDITOR


def test_acceptance_rechecks_both_memberships(client, db, make_user, owner, member, club):
    login(client, owner)
    transfer_id = offer(client, club, member).json()["id"]
    db.scalar(
        select(Membership).where(
            Membership.user_id == owner.id, Membership.organization_id == club.id
        )
    ).role = Role.ADMIN  # e.g. ownership already moved some other way
    db.flush()
    login(client, member)
    assert accept(client, transfer_id).status_code == 409
    assert role_of(db, club, member) == Role.EDITOR

    db.scalar(
        select(Membership).where(
            Membership.user_id == owner.id, Membership.organization_id == club.id
        )
    ).role = Role.OWNER
    db.flush()
    login(client, owner)
    assert remove(client, club, member).status_code == 204
    assert client.get(f"/api/v1/orgs/{club.id}/ownership-transfer").json() is None
    _join(db, member, club, Role.VIEWER)  # rejoining doesn't revive the offer
    login(client, member)
    assert offers(client) == []
    assert accept(client, transfer_id).status_code == 409
