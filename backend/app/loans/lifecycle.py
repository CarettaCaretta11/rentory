"""Loss closure and repair lifecycle (M10: ITEM-LIFECYCLE-01..07, BR-LOAN-03). Owner: Minh.

Lull's status change (PATCH /providers/{p}/assets/{a}/status) calls check_status_change() before
it saves, so the generic edit can't skip these checks (ITEM-LIFECYCLE-01):

- Lost (03, 04): needs re-auth (action `asset.lose`, target the asset id) and the reason. If the
  asset is out on a loan, an operator who isn't a party to it (BR-03) closes that unit as lost:
  the loan moves on under BR-RETURN-03 (Partially returned or Closed including loss), its history
  gets a "loss_closed" line and the person in charge is told. A unit with an open online return
  request or waiting for inspection is refused: reject the request or inspect it first.
- Leaving Under repair, Lost or Retired for Normal or Under repair (02 repair completion,
  05 recovery, 06 retirement cancellation): the operator confirms an actual inspection
  (`inspected`) and the reason says what they found. Normal is refused while the asset is still
  out on a loan (BR-LOAN-03: only after actual collection and inspection). Recovery never
  reopens a closed loan: only the asset's status changes.
- set_asset_status() records each change in asset_status_history (time, operator, the status
  before and after, i.e. the inspection result, and the reason), apart from loans and users (07).
- Normal -> Under repair (recording damage, 01) and retiring stay ordinary edits; a unit that is
  out stays the borrower's responsibility until it comes back.
"""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User, UserSession
from app.auth.service import consume_reauth
from app.catalog.models import Asset, AssetOperatingStatus
from app.loans.models import LoanEventKind
from app.loans.returns import _check_operator, _recompute, _tell, _units
from app.loans.service import get_for_provider, record_event
from app.loans.state import AssetProgress
from app.reservations.models import ReservationAsset

REAUTH_ACTION = "asset.lose"  # target: the asset id

A = AssetOperatingStatus
P = AssetProgress
_BLOCKED = {A.UNDER_REPAIR, A.LOST, A.RETIRED}
_OUT = (P.ON_LOAN, P.AWAITING_ONLINE_CONFIRMATION, P.AWAITING_INSPECTION)  # unresolved units


def _loan_of(db: Session, asset_id: int) -> int | None:
    """The reservation the asset is out on (or back from but not inspected yet)."""
    return db.scalar(
        select(ReservationAsset.reservation_id).where(
            ReservationAsset.asset_id == asset_id, ReservationAsset.asset_state.in_(_OUT)
        )
    )


def _words(s: AssetOperatingStatus) -> str:
    return s.value.replace("_", " ")


def check_status_change(
    db: Session,
    sess: UserSession,
    asset: Asset,
    new: AssetOperatingStatus,
    inspected: bool,
    reason: str,
    actor: User,
) -> None:
    """Call right before set_asset_status(). Raises HTTPException if refused. Does not commit."""
    old = asset.operating_status
    if new == old:
        return
    if new == A.LOST:
        _lose(db, sess, asset, reason, actor)
    elif old in _BLOCKED and new != A.RETIRED:
        if not inspected:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"Inspect {asset.asset_number} and confirm it before changing it from "
                f"{_words(old)} to {_words(new)}.",
            )
        if new == A.NORMAL and _loan_of(db, asset.id) is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"{asset.asset_number} is still out on a loan. Collect and inspect it first.",
            )


def _lose(db: Session, sess: UserSession, asset: Asset, reason: str, actor: User) -> None:
    rid = _loan_of(db, asset.id)
    if rid is None:
        consume_reauth(db, sess, REAUTH_ACTION, asset.id)
        return
    r = get_for_provider(db, asset.provider_id, rid)  # the reservation row first (lock order)
    _check_operator(db, r, actor.id)
    units = _units(db, r)
    unit, number = units[asset.id]
    if unit.asset_state == P.AWAITING_ONLINE_CONFIRMATION:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{number} has an open online return request on {r.number}. If it didn't come back, "
            "reject the request first.",
        )
    if unit.asset_state == P.AWAITING_INSPECTION:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{number} was collected on {r.number} but isn't inspected yet. Inspect it first.",
        )
    consume_reauth(db, sess, REAUTH_ACTION, asset.id)
    if unit.asset_state != P.ON_LOAN:
        return  # came back and was inspected meanwhile: that loan is already resolved
    unit.asset_state = P.LOSS_CLOSED
    _recompute(r, units)
    record_event(db, r.id, LoanEventKind.LOSS_CLOSED, actor.id, f"{number}: {reason}"[:1000])
    _tell(
        db,
        r,
        set(),
        "reservation.loss_closed",
        f"reservation:{r.id}:loss:{asset.id}",
        f"{r.number}: {number} was closed as lost",
    )
