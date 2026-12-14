"""Provider cancellation and pre-pickup assignment replacement."""

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User
from app.catalog.models import Asset, ItemType
from app.core.time import utcnow
from app.loans.models import LoanEventKind
from app.loans.service import get_for_provider, record_event, release_assignments
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.service import notify
from app.orgs.models import PROVIDER_ROLES, Membership, Organization, OrgStatus
from app.reservations.borrower import cancellation_problem
from app.reservations.impact import CLOSURES, PRE_PICKUP, impacts_for
from app.reservations.impact_schemas import (
    OperatorCancellationIn,
    ReplacementOption,
    ReservationImpactView,
)
from app.reservations.models import Reservation, ReservationAsset
from app.reservations.service import eligible_asset_ids_by_item_type, hold_asset


def _conflict(code: str, message: str) -> HTTPException:
    return HTTPException(409, {"code": code, "message": message})


def _scoped(db: Session, provider_id: int, reservation_id: int) -> Reservation:
    row = db.scalar(
        select(Reservation).where(
            Reservation.id == reservation_id,
            Reservation.provider_id == provider_id,
        )
    )
    if row is None:
        raise HTTPException(404, "Not found")
    return row


def _units(db: Session, provider_id: int, ids: set[int]) -> list[ReplacementOption]:
    return (
        [
            ReplacementOption(asset_id=asset_id, asset_number=number)
            for asset_id, number in db.execute(
                select(Asset.id, Asset.asset_number)
                .where(Asset.provider_id == provider_id, Asset.id.in_(ids))
                .order_by(Asset.asset_number, Asset.id)
            )
        ]
        if ids
        else []
    )


def _view(
    db: Session,
    row: Reservation,
    now: datetime,
    locked_assets: set[int] | None = None,
) -> ReservationImpactView:
    impact = impacts_for(db, row.provider_id, [row], now).get(row.id)
    affected = impact.affected_ids if impact else set()
    count = 0
    candidates: set[int] = set()
    if impact and not CLOSURES.intersection(impact.warning.reasons):
        held = impact.held_ids
        count = row.quantity - len(held - affected)
        if count > 0 and len(held) <= row.quantity:
            candidates = (
                eligible_asset_ids_by_item_type(
                    db,
                    item_type_ids=[row.item_type_id],
                    start=row.start_at,
                    end=row.end_at,
                    exclude_reservation_id=row.id,
                    candidate_asset_ids=locked_assets,
                    at=now,
                    refresh_loaded=locked_assets is not None,
                )[row.item_type_id]
                - held
            )
            # A pre-pickup hold can be reopened; never overwrite a physical transaction record.
            candidates.difference_update(
                db.scalars(
                    select(ReservationAsset.asset_id).where(
                        ReservationAsset.reservation_id == row.id,
                        ReservationAsset.asset_id.in_(candidates),
                        ReservationAsset.asset_state.is_not(None),
                    )
                )
            )
    replacements = _units(db, row.provider_id, candidates)
    can_reassign = 0 < count <= len(replacements)
    can_cancel = cancellation_problem(row, now) is None
    return ReservationImpactView(
        reservation_id=row.id,
        reservation_number=row.number,
        status=row.status,
        quantity=row.quantity,
        start_at=row.start_at,
        end_at=row.end_at,
        pickup_deadline=row.pickup_deadline,
        warning=impact.warning if impact else None,
        affected_units=_units(db, row.provider_id, affected),
        replacement_count=max(0, count),
        replacement_options=replacements if can_reassign else [],
        can_reassign=can_reassign,
        can_cancel=can_cancel,
        can_cancel_impact=can_cancel and impact is not None and not can_reassign,
    )


def read_impact(db: Session, provider_id: int, reservation_id: int) -> ReservationImpactView:
    return _view(db, _scoped(db, provider_id, reservation_id), utcnow())


def _lock_provider(db: Session, provider_id: int) -> None:
    active = db.scalar(
        select(Organization.id)
        .where(
            Organization.id == provider_id,
            Organization.status == OrgStatus.ACTIVE,
        )
        .with_for_update(read=True)
    )
    if active is None:
        raise HTTPException(404, "Not found")


def _require_operator(db: Session, provider_id: int, actor_id: int) -> None:
    allowed = db.scalar(
        select(Membership.id)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.organization_id == provider_id,
            Membership.user_id == actor_id,
            Membership.role.in_(PROVIDER_ROLES),
            User.account_state == AccountState.ACTIVE,
        )
    )
    if allowed is None:
        raise HTTPException(403, "Insufficient role")


def _lock_inventory(
    db: Session,
    provider_id: int,
    reservation_id: int,
) -> tuple[Reservation, set[int]]:
    discovery = _scoped(db, provider_id, reservation_id)
    item_id = discovery.item_type_id
    db.execute(
        select(ItemType.id)
        .where(
            ItemType.id == item_id,
            ItemType.provider_id == provider_id,
        )
        .with_for_update(key_share=True)
    ).one()
    # Same-item intake cannot insert a new hold while the item is locked. Include holds
    # whose deadlines could pass while waiting, and take the target in the same order.
    held_item = (
        select(ReservationAsset.reservation_id)
        .join(
            Asset,
            Asset.id == ReservationAsset.asset_id,
        )
        .where(
            ReservationAsset.reservation_id == Reservation.id,
            (ReservationAsset.released_at.is_(None))
            | ReservationAsset.asset_state.in_(
                [
                    AssetProgress.ON_LOAN,
                    AssetProgress.AWAITING_ONLINE_CONFIRMATION,
                    AssetProgress.AWAITING_INSPECTION,
                ]
            ),
            Asset.item_type_id == item_id,
            Asset.provider_id == provider_id,
        )
        .exists()
    )
    db.scalars(
        select(Reservation.id)
        .where(
            Reservation.provider_id == provider_id,
            (Reservation.id == reservation_id)
            | (
                Reservation.status.in_(
                    (
                        *PRE_PICKUP,
                        TransactionStatus.ON_LOAN,
                        TransactionStatus.PARTIALLY_RETURNED,
                        TransactionStatus.AWAITING_INSPECTION,
                    )
                )
                & held_item
            ),
        )
        .order_by(Reservation.id)
        .with_for_update()
    ).all()
    row = get_for_provider(db, provider_id, reservation_id)
    assets = set(
        db.scalars(
            select(Asset.id)
            .where(
                Asset.provider_id == provider_id,
                Asset.item_type_id == item_id,
            )
            .order_by(Asset.id)
            .with_for_update()
        )
    )
    return row, assets


def _validate_open(row: Reservation, now: datetime) -> None:
    if problem := cancellation_problem(row, now):
        raise _conflict(problem.code, problem.message)


def cancel(
    db: Session,
    provider_id: int,
    reservation_id: int,
    actor_id: int,
    body: OperatorCancellationIn,
) -> ReservationImpactView:
    _lock_provider(db, provider_id)
    if body.intent == "impact_resolution":
        row, assets = _lock_inventory(db, provider_id, reservation_id)
    else:
        row, assets = get_for_provider(db, provider_id, reservation_id), None
    now = utcnow()
    _require_operator(db, provider_id, actor_id)
    if row.status == TransactionStatus.CANCELLED:
        return _view(db, row, now)
    _validate_open(row, now)
    if body.intent == "impact_resolution":
        view = _view(db, row, now, assets)
        if view.warning is None:
            raise _conflict("impact_resolved", "The impact has already cleared.")
        if view.can_reassign:
            raise _conflict("reassignment_required", "Eligible replacement units are available.")
    row.status = TransactionStatus.CANCELLED
    release_assignments(db, row.id, now)
    record_event(db, row.id, LoanEventKind.CANCELLED, actor_id, body.reason)
    notify(
        db,
        user_id=row.person_in_charge_id,
        event_type="reservation.cancelled",
        event_key=f"reservation:{row.id}:cancelled",
        title=f"Reservation {row.number} was cancelled",
        link=f"/reservations/{row.id}",
    )
    db.flush()
    return _view(db, row, now)


def reassign(
    db: Session,
    provider_id: int,
    reservation_id: int,
    actor_id: int,
    replacements: list[int],
) -> ReservationImpactView:
    if len(set(replacements)) != len(replacements):
        raise HTTPException(422, "Select distinct replacement units.")
    _lock_provider(db, provider_id)
    row, assets = _lock_inventory(db, provider_id, reservation_id)
    now = utcnow()
    _require_operator(db, provider_id, actor_id)
    _validate_open(row, now)
    view = _view(db, row, now, assets)
    if view.warning is None:
        raise _conflict("impact_resolved", "The impact has already cleared.")
    if CLOSURES.intersection(view.warning.reasons):
        raise _conflict("closure_blocks_reassignment", "Changing units cannot resolve a closure.")
    options = {option.asset_id: option.asset_number for option in view.replacement_options}
    if len(replacements) != view.replacement_count or not set(replacements) <= options.keys():
        raise _conflict(
            "replacement_unavailable", "Select the required number of eligible replacements."
        )
    previous = view.affected_units
    for unit in previous:
        assignment = db.get(ReservationAsset, (row.id, unit.asset_id))
        assert assignment is not None
        assignment.released_at = now
    for asset_id in sorted(replacements):
        hold_asset(db, row, asset_id)
    db.flush()
    result = _view(db, row, now, assets)
    if result.warning is not None:
        raise _conflict("impact_remains", "The selected units did not resolve the impact.")
    # Keep the historical unit IDs and asset numbers even if a released row is reopened.
    changes = [f"Released {u.asset_number} (#{u.asset_id})" for u in previous]
    changes.extend(
        f"Assigned {options[asset_id]} (#{asset_id})" for asset_id in sorted(replacements)
    )
    first_event = None
    comment = ""
    for change in changes:
        if comment and len(comment) + len(change) + 2 > 1000:
            event = record_event(db, row.id, LoanEventKind.ASSETS_REASSIGNED, actor_id, comment)
            if first_event is None:
                first_event = event
            comment = ""
        comment = f"{comment}; {change}" if comment else change
    event = record_event(db, row.id, LoanEventKind.ASSETS_REASSIGNED, actor_id, comment)
    db.flush()
    notify(
        db,
        user_id=row.person_in_charge_id,
        event_type="reservation.assets_reassigned",
        event_key=f"reservation:{row.id}:assets_reassigned:{(first_event or event).id}",
        title=f"Units were reassigned for reservation {row.number}",
        link=f"/reservations/{row.id}",
    )
    db.flush()
    return result
