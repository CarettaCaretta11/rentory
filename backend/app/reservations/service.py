"""Reservation logic other areas call. Owner: Lull."""

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

# BR-RES-06: an asset is "taken" over [start, scheduled_end + 60 min). Fixed rule, not a setting.
RELENDING_BUFFER = timedelta(minutes=60)


def assignment_interval(start: datetime, scheduled_end: datetime) -> tuple[datetime, datetime]:
    """Half-open interval an assigned asset is blocked for: [start, end + 60 min)."""
    return start, scheduled_end + RELENDING_BUFFER


def intervals_overlap(a: tuple[datetime, datetime], b: tuple[datetime, datetime]) -> bool:
    """Half-open overlap: [a0, a1) and [b0, b1) touch-but-don't-overlap when a1 == b0."""
    return a[0] < b[1] and b[0] < a[1]


STUB_AVAILABLE = 10


def check_availability(
    db: Session,
    *,
    item_type_id: int,
    start: datetime,
    end: datetime,
    exclude_reservation_id: int | None = None,
) -> int:
    """How many Normal assets of this type can be assigned for the WHOLE interval (ITEM-AVAIL-01).

    STUB: returns a constant until Lull implements it (target Nov 25). Signature is final.
    `exclude_reservation_id` lets Minh re-check an extension without counting the loan itself.
    """
    return STUB_AVAILABLE
