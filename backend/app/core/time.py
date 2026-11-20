"""Time helpers. Rule: store UTC (timestamptz), convert to KST only for display/business days."""

from datetime import UTC, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9), name="KST")


def utcnow() -> datetime:
    """Timezone-aware 'now' in UTC. Never use datetime.now() / datetime.utcnow() directly."""
    return datetime.now(UTC)


def to_kst(dt: datetime) -> datetime:
    return dt.astimezone(KST)


def is_half_hour_step(dt: datetime) -> bool:
    """Reservation times must sit on :00 or :30 in KST (OE-06, BR-RES-01)."""
    k = to_kst(dt)
    return k.minute in (0, 30) and k.second == 0 and k.microsecond == 0
