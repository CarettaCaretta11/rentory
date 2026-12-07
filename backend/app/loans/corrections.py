"""Factual corrections of returned units (M11: RETURN-INSPECT-08, BR-06). Owner: Minh (built by
Kamran).

An eligible operator (provider staff who isn't a party, BR-03) corrects one handed-over unit's
collection time or inspection result, after re-authenticating and giving a reason of 1-1000
characters. The unit keeps the corrected value; a LoanCorrection row keeps the previous one, so
the original and every revision stay (RETURN-INSPECT-08). The reservation's history gets a
"corrected" line and the person in charge and the requester are notified (RETURN-INSPECT-09).

- Collection time: between the pickup and now, and not after the unit's inspection.
- Inspection result: Normal <-> Damaged, only for an inspected unit. Damaged puts the asset Under
  repair, like an ordinary inspection; it's refused once the asset was handed to a later borrower
  (BR-06). Normal leaves the asset's operating status alone: whoever repaired it sets it back in
  Inventory.
- Not supported: correcting a unit back to "not collected" (making a finished loan unresolved
  again). That changes availability for later reservations and is left for a later release.
"""

from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User, UserSession
from app.auth.service import consume_reauth
from app.catalog.models import Asset, AssetOperatingStatus
from app.catalog.service import set_asset_status
from app.core.time import to_kst
from app.loans.models import CorrectionField, LoanCorrection, LoanEventKind
from app.loans.returns import _check_operator, _recompute, _requesters, _tell, _units
from app.loans.schemas import CorrectionIn, CorrectionOut
from app.loans.service import record_event
from app.loans.state import AssetProgress
from app.reservations.models import InspectionResult, Reservation, ReservationAsset

REAUTH_ACTION = "loan.correct"  # target "<reservation id>:<asset id>"


def _kst(at: datetime) -> str:
    return f"{to_kst(at):%Y-%m-%d %H:%M} KST"


def _result_text(result: InspectionResult | None, reason: str | None) -> str:
    if result == InspectionResult.DAMAGED:
        return f"damaged: {reason}" if reason else "damaged"
    return result.value if result else "not inspected"


def list_corrections(db: Session, r: Reservation) -> list[CorrectionOut]:
    rows = db.execute(
        select(LoanCorrection, Asset.asset_number, User.name)
        .join(Asset, Asset.id == LoanCorrection.asset_id)
        .outerjoin(User, User.id == LoanCorrection.actor_id)
        .where(LoanCorrection.reservation_id == r.id)
        .order_by(LoanCorrection.created_at.desc(), LoanCorrection.id.desc())
    ).all()
    return [
        CorrectionOut(
            id=c.id,
            asset_id=c.asset_id,
            asset_number=number,
            field=c.field,
            old_value=c.old_value,
            new_value=c.new_value,
            reason=c.reason,
            actor_name=name,
            created_at=c.created_at,
        )
        for c, number, name in rows
    ]


def _handed_over_later(db: Session, r: Reservation, ra: ReservationAsset) -> bool:
    """BR-06: was this asset handed to a later borrower after this unit's inspection?"""
    later = db.scalar(
        select(ReservationAsset.reservation_id)
        .join(Reservation, Reservation.id == ReservationAsset.reservation_id)
        .where(
            ReservationAsset.asset_id == ra.asset_id,
            ReservationAsset.reservation_id != r.id,
            ReservationAsset.asset_state.is_not(None),
            Reservation.picked_up_at >= ra.inspected_at,
        )
        .limit(1)
    )
    return later is not None


def correct(
    db: Session,
    sess: UserSession,
    r: Reservation,
    operator_id: int,
    data: CorrectionIn,
    now: datetime,
) -> None:
    """Does not commit. `r` must be row-locked (service.get_for_provider)."""
    _check_operator(db, r, operator_id)
    units = _units(db, r)
    if data.asset_id not in units:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    ra, number = units[data.asset_id]
    consume_reauth(db, sess, REAUTH_ACTION, f"{r.id}:{data.asset_id}")
    reason = data.reason

    if data.collected_at is not None:
        if ra.collected_at is None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{number} hasn't been collected yet.")
        new = data.collected_at
        latest = ra.inspected_at or now
        if r.picked_up_at is None or not r.picked_up_at <= new <= latest:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "The collection time must be after the pickup and not after the inspection "
                "(or now).",
            )
        if new == ra.collected_at:
            raise HTTPException(status.HTTP_409_CONFLICT, "That is already the collection time.")
        field, old_text, new_text = CorrectionField.COLLECTED_AT, _kst(ra.collected_at), _kst(new)
        ra.collected_at = new
    else:
        if ra.inspected_at is None:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{number} hasn't been inspected yet.")
        result = data.inspection_result
        if result == ra.inspection_result:
            raise HTTPException(status.HTTP_409_CONFLICT, f"{number} is already {result.value}.")
        field = CorrectionField.INSPECTION_RESULT
        old_text = _result_text(ra.inspection_result, ra.inspection_reason)
        if result == InspectionResult.DAMAGED:
            if _handed_over_later(db, r, ra):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"{number} was already handed to a later borrower, so its result can't be "
                    "changed to damaged (BR-06).",
                )
            asset = db.scalar(
                select(Asset)
                .where(Asset.id == ra.asset_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            operator = db.get(User, operator_id)
            note = f"Corrected to damaged on return of {r.number}: {reason}"[:1000]
            set_asset_status(db, asset, AssetOperatingStatus.UNDER_REPAIR, note, operator)
            ra.asset_state = AssetProgress.INSPECTED_DAMAGED
            ra.inspection_reason = reason
        else:
            ra.asset_state = AssetProgress.INSPECTED_NORMAL
            ra.inspection_reason = None
        ra.inspection_result = result
        new_text = _result_text(result, ra.inspection_reason)

    correction = LoanCorrection(
        reservation_id=r.id,
        asset_id=ra.asset_id,
        field=field,
        old_value=old_text,
        new_value=new_text,
        reason=reason,
        actor_id=operator_id,
    )
    db.add(correction)
    _recompute(r, units)  # both inspected states resolve the unit, so the status stays
    label = "collection time" if field == CorrectionField.COLLECTED_AT else "inspection result"
    record_event(
        db,
        r.id,
        LoanEventKind.CORRECTED,
        operator_id,
        f"{number} {label}: {old_text} → {new_text}. Reason: {reason}"[:1000],
    )
    db.flush()
    _tell(
        db,
        r,
        _requesters(db, r, [ra.asset_id]),
        "reservation.corrected",
        f"reservation:{r.id}:correction:{correction.id}",
        f"{r.number}: the {label} of {number} was corrected",
    )
    db.flush()
