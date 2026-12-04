"""Provider Admin counter settings (BR-RES-02)."""

import pytest

from app.orgs.models import Membership, Organization, OrgKind, Role
from app.orgs.schemas import Counter
from app.orgs.service import get_lending_policy
from tests.conftest import login

COUNTER = {"place_name": "Clubs Union office", "location_guidance": "Student Center 2F"}


@pytest.fixture
def provider(db) -> Organization:
    org = Organization(kind=OrgKind.PROVIDER, name="Clubs Union")
    db.add(org)
    db.flush()
    return org


def _staff(db, make_user, provider: Organization, role: Role):
    user = make_user()
    db.add(Membership(user_id=user.id, organization_id=provider.id, role=role))
    db.flush()
    return user


def url(provider: Organization) -> str:
    return f"/api/v1/providers/{provider.id}/counter"


def test_admin_sets_and_changes_the_counter(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    assert client.get(url(provider)).json() is None

    assert client.put(url(provider), json=COUNTER).json() == COUNTER
    r = client.put(url(provider), json={**COUNTER, "place_name": "  Room 101  "})
    assert r.json()["place_name"] == "Room 101"
    assert client.get(url(provider)).json()["place_name"] == "Room 101"
    assert get_lending_policy(db, provider.id).counter == Counter(
        place_name="Room 101", location_guidance="Student Center 2F"
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("place_name", ""),
        ("place_name", "   "),
        ("place_name", "x" * 101),
        ("location_guidance", ""),
        ("location_guidance", "x" * 201),
    ],
)
def test_invalid_counter_is_rejected_and_not_saved(client, db, make_user, provider, field, value):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    r = client.put(url(provider), json={**COUNTER, field: value})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"][-1] == field
    assert get_lending_policy(db, provider.id).counter is None


def test_longest_allowed_values_are_accepted(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    r = client.put(url(provider), json={"place_name": "x" * 100, "location_guidance": "y" * 200})
    assert r.status_code == 200


def test_operator_can_read_but_not_change_the_counter(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_OPERATOR))
    assert client.get(url(provider)).status_code == 200
    assert client.put(url(provider), json=COUNTER).status_code == 403


def test_outsiders_cannot_see_the_counter(client, db, make_user, provider):
    login(client, make_user())
    assert client.get(url(provider)).status_code == 404
    assert client.put(url(provider), json=COUNTER).status_code == 404
