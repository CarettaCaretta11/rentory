"""M1: state machine against the SRS 4.10 table and BR-RETURN-03. No DB needed."""

from itertools import combinations_with_replacement, product

import pytest

from app.loans.state import (
    AssetProgress,
    TransactionStatus,
    can_transition,
    compute_transaction_status,
)

S = TransactionStatus
P = AssetProgress

# Copied by hand from the SRS 4.10 table (v2.0, p. 30-31), one entry per row.
SRS_TABLE = {
    S.PENDING_APPROVAL: {S.CONFIRMED, S.REJECTED, S.CANCELLED, S.EXPIRED},
    S.CONFIRMED: {S.ON_LOAN, S.CANCELLED, S.EXPIRED},
    S.ON_LOAN: {S.PARTIALLY_RETURNED, S.AWAITING_INSPECTION, S.RETURNED, S.CLOSED_INCLUDING_LOSS},
    S.PARTIALLY_RETURNED: {
        S.PARTIALLY_RETURNED,
        S.AWAITING_INSPECTION,
        S.RETURNED,
        S.CLOSED_INCLUDING_LOSS,
    },
    S.AWAITING_INSPECTION: {S.RETURNED, S.CLOSED_INCLUDING_LOSS},
    # Last row: "no ordinary transition to a new loan"
    S.REJECTED: set(),
    S.CANCELLED: set(),
    S.EXPIRED: set(),
    S.RETURNED: set(),
    S.CLOSED_INCLUDING_LOSS: set(),
}


def test_table_covers_every_status():
    assert set(SRS_TABLE) == set(S)


@pytest.mark.parametrize(("frm", "to"), list(product(S, S)))
def test_can_transition_matches_srs_table(frm, to):
    # all 100 pairs: allowed exactly when the SRS row lists it
    assert can_transition(frm, to) is (to in SRS_TABLE[frm])


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        # nothing collected yet -> on loan
        ([P.ON_LOAN], S.ON_LOAN),
        ([P.ON_LOAN, P.ON_LOAN], S.ON_LOAN),
        ([P.AWAITING_ONLINE_CONFIRMATION], S.ON_LOAN),  # photos sent is not collection
        ([P.ON_LOAN, P.AWAITING_ONLINE_CONFIRMATION], S.ON_LOAN),
        # some uncollected + some collected or loss-closed -> partially returned
        ([P.ON_LOAN, P.AWAITING_INSPECTION], S.PARTIALLY_RETURNED),
        ([P.ON_LOAN, P.INSPECTED_NORMAL], S.PARTIALLY_RETURNED),
        ([P.ON_LOAN, P.INSPECTED_DAMAGED], S.PARTIALLY_RETURNED),
        ([P.AWAITING_ONLINE_CONFIRMATION, P.LOSS_CLOSED], S.PARTIALLY_RETURNED),
        # none uncollected, some still waiting for inspection -> awaiting inspection
        ([P.AWAITING_INSPECTION], S.AWAITING_INSPECTION),
        ([P.AWAITING_INSPECTION, P.INSPECTED_NORMAL], S.AWAITING_INSPECTION),
        ([P.AWAITING_INSPECTION, P.LOSS_CLOSED], S.AWAITING_INSPECTION),
        # all resolved
        ([P.INSPECTED_NORMAL, P.INSPECTED_NORMAL], S.RETURNED),
        ([P.INSPECTED_DAMAGED], S.RETURNED),  # damage doesn't block closure (RETURN-INSPECT-01)
        ([P.INSPECTED_NORMAL, P.INSPECTED_DAMAGED], S.RETURNED),
        ([P.INSPECTED_NORMAL, P.LOSS_CLOSED], S.CLOSED_INCLUDING_LOSS),
        ([P.LOSS_CLOSED], S.CLOSED_INCLUDING_LOSS),
    ],
)
def test_compute_transaction_status(states, expected):  # BR-RETURN-03
    assert compute_transaction_status(states) is expected


def test_no_handed_over_assets_is_an_error():
    with pytest.raises(ValueError):
        compute_transaction_status([])


@pytest.mark.parametrize("states", list(combinations_with_replacement(P, 3)))
def test_computed_status_is_reachable_from_on_loan(states):
    # whatever the assets look like, the result is on loan or a status the table allows from it
    result = compute_transaction_status(states)
    assert result is S.ON_LOAN or can_transition(S.ON_LOAN, result)
