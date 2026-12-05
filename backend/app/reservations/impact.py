"""Read current pre-pickup impacts from the same assignment facts as L4."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.catalog.models import Asset, AssetOperatingStatus
from app.core.time import to_kst
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import ProviderClosureDay
from app.reservations.impact_schemas import ImpactKind, ImpactReason, ImpactTask, ImpactWarning
from app.reservations.models import Reservation, ReservationAsset
from app.reservations.service import (
    RELENDING_BUFFER,
    assignment_blocked_interval,
    assignment_interval,
    assignment_is_logically_expired,
    intervals_overlap,
    unknown_readiness,
)

PRE_PICKUP = (TransactionStatus.PENDING_APPROVAL, TransactionStatus.CONFIRMED)
CLOSURES = {"pickup_closure", "return_closure"}


def is_open(reservation: Reservation, at: datetime) -> bool:
    if reservation.picked_up_at is not None:
        return False
    if reservation.status == TransactionStatus.PENDING_APPROVAL:
        return at < reservation.approval_deadline
    return reservation.status == TransactionStatus.CONFIRMED and at < reservation.pickup_deadline


@dataclass
class Impact:
    warning: ImpactWarning
    affected_ids: set[int]
    held_ids: set[int]


@dataclass(frozen=True)
class UnitImpact:
    reason: ImpactReason
    ready_at: datetime | None = None
    impossible: bool = False
    uncertain: bool = False


def _other_hold(
    target: Reservation, row: ReservationAsset, source: Reservation, now: datetime
) -> UnitImpact | None:
    if source.id == target.id or assignment_is_logically_expired(row, source, now):
        return None
    requested = assignment_interval(target.start_at, target.end_at)
    if unknown_readiness(row.asset_state, source.end_at, now):
        if row.asset_state == AssetProgress.AWAITING_INSPECTION and row.collected_at is not None:
            earliest = max(now, row.collected_at + RELENDING_BUFFER)
        else:
            earliest = now + RELENDING_BUFFER
        reason = (
            "awaiting_inspection"
            if row.asset_state == AssetProgress.AWAITING_INSPECTION
            else "overdue"
        )
        return UnitImpact(reason, earliest, uncertain=True)
    if row.released_at is not None and row.asset_state != AssetProgress.INSPECTED_NORMAL:
        return None
    blocked = assignment_blocked_interval(row)
    if not intervals_overlap(requested, blocked):
        return None
    if blocked[0] >= target.start_at:
        return UnitImpact("assignment_conflict", impossible=True)
    if row.asset_state == AssetProgress.INSPECTED_NORMAL and blocked[1] <= now:
        # The booked start may have passed while the asset was waiting to be ready.
        return None
    # A pending hold is a competing booking, not evidence that the unit has returned.
    reason = "assignment_conflict" if row.asset_state is None else "relending_buffer"
    return UnitImpact(reason, blocked[1])


def _classify(
    reservation: Reservation, reasons: set[ImpactReason], units: list[UnitImpact]
) -> ImpactWarning:
    readiness = max((unit.ready_at for unit in units if unit.ready_at is not None), default=None)
    hard_block = bool(CLOSURES & reasons) or any(unit.impossible for unit in units)
    uncertain = any(unit.uncertain for unit in units)
    kind: ImpactKind
    if hard_block or (readiness is not None and readiness >= reservation.pickup_deadline):
        kind = "non_fulfillment"
    elif uncertain:
        kind = "readiness_unconfirmed"
    else:
        kind = "delayed"
    return ImpactWarning(
        kind=kind,
        earliest_handover_at=None if hard_block or uncertain else readiness,
        reasons=sorted(reasons),
    )


def impacts_for(
    db: Session, provider_id: int, reservations: list[Reservation], now: datetime
) -> dict[int, Impact]:
    """Batch the closure, held-asset, and competing-assignment reads for a provider."""
    targets = {r.id: r for r in reservations if r.provider_id == provider_id and is_open(r, now)}
    if not targets:
        return {}
    closures = set(
        db.scalars(
            select(ProviderClosureDay.day).where(ProviderClosureDay.provider_id == provider_id)
        )
    )
    holds = defaultdict(dict)
    candidates = set()
    for reservation_id, asset_id, status in db.execute(
        select(ReservationAsset.reservation_id, Asset.id, Asset.operating_status)
        .join(Asset, Asset.id == ReservationAsset.asset_id)
        .where(
            ReservationAsset.reservation_id.in_(targets),
            ReservationAsset.released_at.is_(None),
        )
    ):
        holds[reservation_id][asset_id] = status
        candidates.add(asset_id)
    others = defaultdict(list)
    if candidates:
        earliest_start = min(row.start_at for row in targets.values())
        for row, source in db.execute(
            select(ReservationAsset, Reservation)
            .join(Reservation, Reservation.id == ReservationAsset.reservation_id)
            .where(
                ReservationAsset.asset_id.in_(candidates),
                or_(
                    ReservationAsset.released_at.is_(None),
                    ReservationAsset.asset_state.in_(
                        [
                            AssetProgress.ON_LOAN,
                            AssetProgress.AWAITING_ONLINE_CONFIRMATION,
                            AssetProgress.AWAITING_INSPECTION,
                        ]
                    ),
                    and_(
                        ReservationAsset.asset_state == AssetProgress.INSPECTED_NORMAL,
                        or_(
                            ReservationAsset.collected_at > earliest_start - RELENDING_BUFFER,
                            ReservationAsset.inspected_at > earliest_start,
                        ),
                    ),
                ),
            )
            .execution_options(populate_existing=True)
        ):
            others[row.asset_id].append((row, source))
    result = {}
    for reservation_id, target in targets.items():
        reasons: set[ImpactReason] = set()
        if to_kst(target.start_at).date() in closures:
            reasons.add("pickup_closure")
        if to_kst(target.end_at).date() in closures:
            reasons.add("return_closure")
        affected = set()
        unit_impacts = []
        for asset_id, status in holds[reservation_id].items():
            if status != AssetOperatingStatus.NORMAL:
                problems = [UnitImpact("asset_unavailable", impossible=True)]
            else:
                problems = [
                    problem
                    for row, source in others[asset_id]
                    if (problem := _other_hold(target, row, source, now)) is not None
                ]
            if problems:
                affected.add(asset_id)
                unit_impacts.extend(problems)
                reasons.update(problem.reason for problem in problems)
        if len(holds[reservation_id]) != target.quantity:
            reasons.add("assignment_conflict")
            unit_impacts.append(UnitImpact("assignment_conflict", impossible=True))
        if reasons:
            result[reservation_id] = Impact(
                _classify(target, reasons, unit_impacts),
                affected,
                set(holds[reservation_id]),
            )
    return result


def impact_tasks(db: Session, provider_id: int, now: datetime) -> list[ImpactTask]:
    rows = list(
        db.scalars(
            select(Reservation)
            .where(
                Reservation.provider_id == provider_id,
                Reservation.picked_up_at.is_(None),
                or_(
                    and_(Reservation.status == PRE_PICKUP[0], Reservation.approval_deadline > now),
                    and_(Reservation.status == PRE_PICKUP[1], Reservation.pickup_deadline > now),
                ),
            )
            .order_by(Reservation.start_at, Reservation.id)
        )
    )
    impacts = impacts_for(db, provider_id, rows, now)
    return [
        ImpactTask(
            reservation_id=r.id,
            reservation_number=r.number,
            item_name=r.item_name_snapshot,
            quantity=r.quantity,
            status=r.status,
            start_at=r.start_at,
            end_at=r.end_at,
            pickup_deadline=r.pickup_deadline,
            warning=impacts[r.id].warning,
        )
        for r in rows
        if r.id in impacts
    ]
