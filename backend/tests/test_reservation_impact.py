from datetime import timedelta

import pytest

from app.catalog.models import Asset, AssetOperatingStatus
from app.core.time import to_kst
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import ProviderClosureDay, Role
from app.reservations import borrower
from app.reservations.impact import impact_tasks, impacts_for
from app.reservations.models import ReservationAsset
from app.reservations.service import assignment_interval
from tests.conftest import login
from tests.test_borrower_reservation_reads import VIEWER_FIELDS
from tests.test_borrower_reservation_reads import scenario as scenario
from tests.test_reservation_models import _reservation
from tests.test_reservation_models import reservation_data as reservation_data


@pytest.fixture
def impact_setup(db, scenario):
    data, membership, target = scenario
    target.quantity = 1
    unit = Asset(
        provider_id=target.provider_id, item_type_id=target.item_type_id, asset_number="Tent-1"
    )
    db.add(unit)
    db.flush()
    db.add(
        ReservationAsset(
            reservation_id=target.id,
            asset_id=unit.id,
            blocked_from=target.start_at,
            blocked_until=assignment_interval(target.start_at, target.end_at)[1],
        )
    )
    db.flush()
    return data, membership, target, unit


def _earlier(db, data, target, unit, state, collected, inspected=None):
    upstream = _reservation(
        data,
        quantity=1,
        start_at=target.start_at - timedelta(days=1),
        end_at=target.start_at - timedelta(hours=1),
        status=TransactionStatus.ON_LOAN
        if collected is None
        else TransactionStatus.AWAITING_INSPECTION,
    )
    db.add(upstream)
    db.flush()
    db.add(
        ReservationAsset(
            reservation_id=upstream.id,
            asset_id=unit.id,
            asset_state=state,
            blocked_from=upstream.start_at,
            blocked_until=target.start_at,
            collected_at=collected,
            inspected_at=inspected,
            released_at=inspected,
        )
    )
    db.flush()
    return upstream


@pytest.mark.parametrize(("minutes", "kind"), [(0, None), (1, "delayed"), (60, "non_fulfillment")])
def test_full_handover_classification_and_recovery(db, impact_setup, minutes, kind):
    data, _, target, unit = impact_setup
    target.status = TransactionStatus.CONFIRMED
    ready = target.start_at + timedelta(minutes=minutes)
    collected = ready - timedelta(hours=1)
    inspected = collected + timedelta(minutes=5)
    _earlier(db, data, target, unit, AssetProgress.INSPECTED_NORMAL, collected, inspected)
    before = target.start_at - timedelta(minutes=1)
    # For the deadline case, inspection itself is the later timestamp and has already completed.
    if minutes == 60:
        before = inspected
    impacts = impacts_for(db, target.provider_id, [target], before)
    if kind:
        assert impacts[target.id].warning.kind == kind
        assert impacts[target.id].warning.earliest_handover_at == ready
        assert [task.reservation_id for task in impact_tasks(db, target.provider_id, before)] == [
            target.id
        ]
    else:
        assert impacts == {}
    assert impacts_for(db, target.provider_id, [target], ready) == {}


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (AssetProgress.ON_LOAN, "overdue"),
        (AssetProgress.AWAITING_ONLINE_CONFIRMATION, "overdue"),
        (AssetProgress.AWAITING_INSPECTION, "awaiting_inspection"),
    ],
)
def test_unknown_readiness_never_invents_a_return_time(db, impact_setup, state, reason):
    data, _, target, unit = impact_setup
    target.status = TransactionStatus.CONFIRMED
    now = target.start_at - timedelta(minutes=30)
    collected = now if state == AssetProgress.AWAITING_INSPECTION else None
    earlier = _earlier(db, data, target, unit, state, collected)
    warning = impacts_for(db, target.provider_id, [target], now)[target.id].warning
    assert (warning.kind, warning.reasons, warning.earliest_handover_at) == (
        "readiness_unconfirmed",
        [reason],
        None,
    )
    if collected is None:
        earlier.end_at = now
        db.get(ReservationAsset, (earlier.id, unit.id)).blocked_until = now + timedelta(hours=1)
        db.flush()
        assert (
            impacts_for(db, target.provider_id, [target], now)[target.id].warning.kind == "delayed"
        )


def test_closure_endpoints_and_borrower_projection(client, db, impact_setup, monkeypatch):
    data, membership, target, unit = impact_setup
    target.end_at = target.start_at + timedelta(days=2)
    now = target.start_at - timedelta(days=1)
    monkeypatch.setattr(borrower, "utcnow", lambda: now)
    db.add(
        ProviderClosureDay(
            provider_id=target.provider_id,
            day=to_kst(target.start_at).date() + timedelta(days=1),
            created_by_id=data["applicant"].id,
        )
    )
    db.flush()
    assert impacts_for(db, target.provider_id, [target], now) == {}
    endpoint = ProviderClosureDay(
        provider_id=target.provider_id,
        day=to_kst(target.end_at).date(),
        created_by_id=data["applicant"].id,
    )
    db.add(endpoint)
    unit.operating_status = AssetOperatingStatus.UNDER_REPAIR
    db.flush()
    login(client, data["applicant"])
    url = f"/api/v1/orgs/{target.borrower_org_id}/reservations/{target.id}"
    warning = client.get(url).json()["impact"]
    assert set(warning["reasons"]) == {"return_closure", "asset_unavailable"}
    assert set(warning) == {"kind", "reasons", "earliest_handover_at"}
    membership.role = Role.VIEWER
    db.flush()
    assert set(client.get(url).json()) == VIEWER_FIELDS
    db.delete(endpoint)
    unit.operating_status = AssetOperatingStatus.NORMAL
    db.flush()
    assert impacts_for(db, target.provider_id, [target], now) == {}
