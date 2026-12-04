"""get_lending_policy() contract (BR-RES-08)."""

from datetime import date, time, timedelta

import pytest

from app.orgs.models import (
    LendingPolicyVersion,
    Organization,
    OrgKind,
    OrgStatus,
    ProviderCounter,
)
from app.orgs.schemas import Counter, LendingPolicy
from app.orgs.service import get_lending_policy


def test_defaults_match_br_res_08():
    p = LendingPolicy(provider_id=1, version=0)
    assert p.max_period == timedelta(hours=168)
    assert p.min_lead == timedelta(hours=1)
    assert p.advance_limit == timedelta(hours=720)
    assert p.max_quantity_per_reservation == 5
    assert p.max_active_reservations_per_org == 5
    assert p.extension == timedelta(hours=168)
    assert p.extension_total == timedelta(hours=336)
    assert p.operating_weekdays == (0, 1, 2, 3, 4)  # Mon-Fri, BR-RES-02
    assert (p.opening_time, p.closing_time) == (time(12, 0), time(18, 0))
    assert p.closure_dates == ()
    assert p.counter is None


def test_defaults_satisfy_br_res_08_validation():
    p = LendingPolicy(provider_id=1, version=0)
    minutes = [
        p.max_period_minutes,
        p.min_lead_minutes,
        p.advance_limit_minutes,
        p.extension_minutes,
        p.extension_total_minutes,
    ]
    assert all(m > 0 and m % 30 == 0 for m in minutes)
    assert p.min_lead >= timedelta(hours=1)
    assert p.advance_limit >= p.min_lead
    assert p.extension_total > p.max_period
    assert p.opening_time < p.closing_time


def test_snapshot_round_trips_through_json():
    p = LendingPolicy(provider_id=7, version=3, closure_dates=(date(2026, 12, 25),))
    snap = p.model_dump(mode="json")
    assert snap["max_period_minutes"] == 168 * 60
    assert LendingPolicy.model_validate(snap) == p


def test_policy_is_immutable():
    p = LendingPolicy(provider_id=1, version=0)
    with pytest.raises(ValueError):
        p.max_period_minutes = 30  # type: ignore[misc]


def _org(db, kind: OrgKind, status: OrgStatus = OrgStatus.ACTIVE) -> Organization:
    org = Organization(kind=kind, name=f"{kind} org", status=status)
    db.add(org)
    db.flush()
    return org


def test_get_lending_policy_returns_defaults_until_a_version_is_saved(db):
    provider = _org(db, OrgKind.PROVIDER)
    p = get_lending_policy(db, provider.id)
    assert p == LendingPolicy(provider_id=provider.id, version=0)


def test_get_lending_policy_returns_latest_saved_version(db):
    provider = _org(db, OrgKind.PROVIDER)
    defaults = LendingPolicy(provider_id=provider.id, version=0).model_dump(
        exclude={"provider_id", "version", "closure_dates", "counter"}
    )
    for version, max_period in [(1, 60), (2, 90)]:
        db.add(
            LendingPolicyVersion(
                provider_id=provider.id,
                version=version,
                **{**defaults, "max_period_minutes": max_period},
            )
        )
    db.flush()
    p = get_lending_policy(db, provider.id)
    assert (p.version, p.max_period) == (2, timedelta(minutes=90))


def test_get_lending_policy_includes_current_counter(db):
    provider = _org(db, OrgKind.PROVIDER)
    db.add(ProviderCounter(provider_id=provider.id, place_name="Office", location_guidance="2F"))
    db.flush()
    p = get_lending_policy(db, provider.id)
    assert p.counter == Counter(place_name="Office", location_guidance="2F")


def test_get_lending_policy_still_works_for_terminated_provider(db):
    # existing transactions keep being processed after termination (BR-ORG-01/02)
    provider = _org(db, OrgKind.PROVIDER, OrgStatus.TERMINATED)
    assert get_lending_policy(db, provider.id).provider_id == provider.id


@pytest.mark.parametrize("kind", [OrgKind.GROUP, OrgKind.PERSONAL])
def test_get_lending_policy_rejects_borrower_orgs(db, kind):
    org = _org(db, kind)
    with pytest.raises(LookupError):
        get_lending_policy(db, org.id)


def test_get_lending_policy_rejects_unknown_id(db):
    with pytest.raises(LookupError):
        get_lending_policy(db, 999_999)
