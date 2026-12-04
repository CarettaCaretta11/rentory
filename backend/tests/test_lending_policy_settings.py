"""Provider Admin lending policy settings and history (BR-RES-08, RES-POLICY-08)."""

import pytest

from app.orgs.models import LendingPolicyVersion, Membership, Organization, OrgKind, Role
from app.orgs.schemas import LendingPolicy
from app.orgs.service import get_lending_policy
from tests.conftest import login

DEFAULTS = {
    "max_period_minutes": 168 * 60,
    "min_lead_minutes": 60,
    "advance_limit_minutes": 720 * 60,
    "max_quantity_per_reservation": 5,
    "max_active_reservations_per_org": 5,
    "extension_minutes": 168 * 60,
    "extension_total_minutes": 336 * 60,
    "operating_weekdays": [0, 1, 2, 3, 4],
    "opening_time": "12:00:00",
    "closing_time": "18:00:00",
}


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


@pytest.fixture
def admin(db, make_user, provider):
    return _staff(db, make_user, provider, Role.PROVIDER_ADMIN)


def url(provider: Organization, suffix: str = "") -> str:
    return f"/api/v1/providers/{provider.id}/lending-policy{suffix}"


def save(client, provider, base_version=0, **changes):
    return client.put(url(provider), json={**DEFAULTS, **changes, "base_version": base_version})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_period_minutes", 0),
        ("max_period_minutes", 45),  # not a 30-minute unit
        ("min_lead_minutes", 30),  # under 1 hour
        ("advance_limit_minutes", 30),
        ("extension_minutes", 0),
        ("extension_minutes", -30),
        ("extension_total_minutes", 168 * 60),  # must be greater than the max initial period
        ("max_quantity_per_reservation", 0),
        ("max_active_reservations_per_org", 0),
        ("operating_weekdays", []),
        ("operating_weekdays", [7]),
        ("opening_time", "12:15:00"),
        ("closing_time", "12:00:00"),  # not after opening
        ("max_period_minutes", 876_000 * 60 + 30),  # technical ceiling
    ],
)
def test_invalid_values_are_rejected_on_their_field_and_not_saved(
    client, db, admin, provider, field, value
):
    login(client, admin)
    r = save(client, provider, **{field: value})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"][-1] == field
    assert db.query(LendingPolicyVersion).count() == 0


def test_advance_limit_is_compared_with_the_submitted_lead_time(client, admin, provider):
    login(client, admin)
    r = save(client, provider, min_lead_minutes=48 * 60, advance_limit_minutes=24 * 60)
    assert r.json()["detail"][0]["loc"][-1] == "advance_limit_minutes"


def test_boundary_values_and_limits_above_the_defaults_are_allowed(client, admin, provider):
    login(client, admin)
    r = save(
        client,
        provider,
        min_lead_minutes=60,
        advance_limit_minutes=60,  # equal to the lead time
        max_period_minutes=2000 * 60,  # far above the 168 h default
        extension_total_minutes=2000 * 60 + 30,
        max_quantity_per_reservation=50,
        operating_weekdays=[6, 0, 6],
        opening_time="00:00",
        closing_time="23:30",
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1
    assert r.json()["operating_weekdays"] == [0, 6]


def test_each_save_is_a_new_version_and_old_versions_are_kept(client, db, admin, provider):
    login(client, admin)
    assert client.get(url(provider)).json()["version"] == 0
    save(client, provider, max_quantity_per_reservation=3)
    r = save(client, provider, base_version=1, max_quantity_per_reservation=8)
    assert r.json()["version"] == 2

    policy = get_lending_policy(db, provider.id)
    assert (policy.version, policy.max_quantity_per_reservation) == (2, 8)
    assert (policy.closure_dates, policy.counter) == ((), None)  # not part of this feature

    history = client.get(url(provider, "/history")).json()
    assert [(v["version"], v["max_quantity_per_reservation"]) for v in history] == [
        (2, 8),
        (1, 3),
        (0, 5),
    ]
    assert history[0]["saved_by"] == admin.name
    assert history[-1]["saved_at"] is None


def test_saving_the_current_values_again_creates_no_version(client, db, admin, provider):
    login(client, admin)
    assert save(client, provider, max_quantity_per_reservation=3).json()["version"] == 1
    retry = save(client, provider, max_quantity_per_reservation=3)  # e.g. lost response, resent
    assert retry.status_code == 200
    assert retry.json()["version"] == 1
    assert db.query(LendingPolicyVersion).count() == 1


def test_saving_over_a_newer_version_is_a_conflict(client, db, make_user, admin, provider):
    other_admin = _staff(db, make_user, provider, Role.PROVIDER_ADMIN)
    login(client, other_admin)
    save(client, provider, max_quantity_per_reservation=3)

    login(client, admin)
    r = save(client, provider, base_version=0, max_quantity_per_reservation=9)
    assert r.status_code == 409
    assert r.json()["detail"]["current"]["version"] == 1
    assert get_lending_policy(db, provider.id).max_quantity_per_reservation == 3


def test_operator_can_read_but_not_change_the_policy(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_OPERATOR))
    assert client.get(url(provider)).status_code == 200
    assert client.get(url(provider, "/history")).status_code == 200
    assert save(client, provider, max_quantity_per_reservation=3).status_code == 403


def test_outsiders_cannot_see_that_the_policy_exists(client, db, make_user, provider):
    other_provider = Organization(kind=OrgKind.PROVIDER, name="Other provider")
    db.add(other_provider)
    db.flush()
    login(client, _staff(db, make_user, other_provider, Role.PROVIDER_ADMIN))
    assert client.get(url(provider)).status_code == 404
    assert save(client, provider, max_quantity_per_reservation=3).status_code == 404

    login(client, make_user(is_platform_admin=True))  # platform role grants no provider access
    assert client.get(url(provider)).status_code == 404


def test_borrower_org_id_is_not_a_provider(client, db, make_user):
    owner = make_user()
    personal_org_id = db.query(Membership).filter_by(user_id=owner.id).one().organization_id
    login(client, owner)
    assert client.get(f"/api/v1/providers/{personal_org_id}/lending-policy").status_code == 404


def test_snapshot_of_a_saved_version_round_trips(client, db, admin, provider):
    login(client, admin)
    save(client, provider, operating_weekdays=[5, 6], opening_time="09:30")
    policy = get_lending_policy(db, provider.id)
    assert LendingPolicy.model_validate(policy.model_dump(mode="json")) == policy
    assert policy.operating_weekdays == (5, 6)
