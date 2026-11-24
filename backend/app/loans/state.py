"""Reservation/loan state machine (M1). Pure functions, no DB. Owner: Minh.

SRS: 4.10 state table, RES-STATE-01..06, BR-RETURN-03, Appendix B.1.

Kept in its own module (not service.py) so `reservations/models.py` can import the enums for
its `status` column without an import cycle once `loans/service.py` imports the models.
"""

from collections.abc import Iterable
from enum import StrEnum


class TransactionStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    CONFIRMED = "confirmed"
    ON_LOAN = "on_loan"
    PARTIALLY_RETURNED = "partially_returned"
    AWAITING_INSPECTION = "awaiting_inspection"
    RETURNED = "returned"
    CLOSED_INCLUDING_LOSS = "closed_including_loss"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class AssetProgress(StrEnum):
    """Where one handed-over asset is within one loan (RES-STATE-01, BR-RETURN-03)."""

    ON_LOAN = "on_loan"  # not returned
    AWAITING_ONLINE_CONFIRMATION = "awaiting_online_confirmation"  # photos sent, not collected
    AWAITING_INSPECTION = "awaiting_inspection"  # collected, not inspected yet
    INSPECTED_NORMAL = "inspected_normal"
    INSPECTED_DAMAGED = "inspected_damaged"  # resolves the loan; the asset goes under repair
    LOSS_CLOSED = "loss_closed"


S = TransactionStatus
_AFTER_COLLECTION = {
    S.PARTIALLY_RETURNED,
    S.AWAITING_INSPECTION,
    S.RETURNED,
    S.CLOSED_INCLUDING_LOSS,
}

# The 4.10 table, row by row. Statuses with no entry are terminal (RES-STATE-06).
ALLOWED_TRANSITIONS: dict[TransactionStatus, frozenset[TransactionStatus]] = {
    S.PENDING_APPROVAL: frozenset({S.CONFIRMED, S.REJECTED, S.CANCELLED, S.EXPIRED}),
    S.CONFIRMED: frozenset({S.ON_LOAN, S.CANCELLED, S.EXPIRED}),
    S.ON_LOAN: frozenset(_AFTER_COLLECTION),
    S.PARTIALLY_RETURNED: frozenset(_AFTER_COLLECTION),  # the table lists the self-loop
    S.AWAITING_INSPECTION: frozenset({S.RETURNED, S.CLOSED_INCLUDING_LOSS}),
}


def can_transition(from_status: TransactionStatus, to_status: TransactionStatus) -> bool:
    """True only for the ordinary transitions in the SRS 4.10 table.

    A recompute that lands on the same status (e.g. one of two waiting assets inspected) is not
    a transition: callers only check when the status actually changes. Factual corrections
    (BR-06, M11) are not ordinary transitions and don't go through this check.
    """
    return to_status in ALLOWED_TRANSITIONS.get(from_status, frozenset())


_UNCOLLECTED = {AssetProgress.ON_LOAN, AssetProgress.AWAITING_ONLINE_CONFIRMATION}


def compute_transaction_status(asset_states: Iterable[AssetProgress]) -> TransactionStatus:
    """Status of a loan after handover, from its handed-over assets' progress (BR-RETURN-03).

    Assets that were reserved but not handed over (client QA #4) are not passed in.
    """
    states = list(asset_states)
    if not states:
        raise ValueError("a loan has at least one handed-over asset")

    if any(s in _UNCOLLECTED for s in states):
        if all(s in _UNCOLLECTED for s in states):
            return S.ON_LOAN  # an online return request alone is not collection
        return S.PARTIALLY_RETURNED
    if AssetProgress.AWAITING_INSPECTION in states:
        return S.AWAITING_INSPECTION
    if AssetProgress.LOSS_CLOSED in states:
        return S.CLOSED_INCLUDING_LOSS
    return S.RETURNED
