"""M10: loss closure and repair lifecycle (ITEM-LIFECYCLE-01..06, BR-LOAN-03)."""

from sqlalchemy import select

from app.catalog.models import Asset, AssetStatusHistory
from app.loans.models import LoanEvent, LoanEventKind
from app.notifications.models import Notification
from app.orgs.models import Role
from tests.test_loans_corrections import PASSWORD
from tests.test_loans_corrections import s as s  # TENT-001 back and inspected, TENT-002 out
from tests.test_loans_inspection import _collect
from tests.test_loans_review import _join


def _set(client, db, s, number, status, reauth=False, **body):
    asset = db.get(Asset, s["id"][number])
    db.refresh(asset)
    if reauth:
        grant = {"password": PASSWORD, "action": "asset.lose", "target": str(asset.id)}
        assert client.post("/api/v1/auth/reauth", json=grant).status_code == 204
    return client.patch(
        f"/api/v1/providers/{s['provider'].id}/assets/{asset.id}/status",
        json={"version": asset.version, "status": status, "reason": "Looked at it", **body},
    )


def _status(db, s):
    db.refresh(s["r"])
    return s["r"].status


def test_loss_closes_the_unreturned_unit(client, db, s):
    res = _set(client, db, s, "TENT-002", "lost")
    assert (res.status_code, res.json()["detail"]) == (403, "reauth_required")

    res = _set(client, db, s, "TENT-002", "lost", reauth=True, reason="Left on the mountain")
    assert res.status_code == 200, res.text
    assert res.json()["asset"]["operating_status"] == "lost"
    assert _status(db, s) == "closed_including_loss"  # TENT-001 was inspected, TENT-002 lost
    event = db.scalar(select(LoanEvent).where(LoanEvent.kind == LoanEventKind.LOSS_CLOSED))
    assert event.comment == "TENT-002: Left on the mountain"
    titles = db.scalars(select(Notification.title).where(Notification.user_id == s["applicant"].id))
    assert any("TENT-002 was closed as lost" in t for t in titles)

    # recovery is a new event; the closed loan stays closed (ITEM-LIFECYCLE-05)
    assert _set(client, db, s, "TENT-002", "normal").status_code == 422  # not inspected
    res = _set(client, db, s, "TENT-002", "under_repair", inspected=True, reason="Found, torn")
    assert res.status_code == 200, res.text
    assert _status(db, s) == "closed_including_loss"


def test_loss_by_a_party_is_refused(client, db, s):
    _join(db, s["operator"], s["club"], Role.VIEWER)  # BR-03
    res = _set(client, db, s, "TENT-002", "lost", reauth=True)
    assert res.status_code == 403
    assert "BR-03" in res.json()["detail"]


def test_loss_waits_for_the_inspection(client, db, s):
    _collect(client, s, "TENT-002")
    res = _set(client, db, s, "TENT-002", "lost", reauth=True)
    assert res.status_code == 409
    assert "Inspect it first" in res.json()["detail"]


def test_repair_completion(client, db, s):
    # recording damage on a unit that is out keeps it on the loan (ITEM-LIFECYCLE-01)
    assert _set(client, db, s, "TENT-002", "under_repair").status_code == 200
    assert _status(db, s) == "partially_returned"
    res = _set(client, db, s, "TENT-002", "normal", inspected=True)
    assert res.status_code == 409  # still out: collect and inspect first (BR-LOAN-03)

    assert _set(client, db, s, "TENT-001", "under_repair").status_code == 200
    assert _set(client, db, s, "TENT-001", "normal").status_code == 422
    res = _set(client, db, s, "TENT-001", "normal", inspected=True, reason="Pole replaced")
    assert res.status_code == 200, res.text
    last = db.scalars(
        select(AssetStatusHistory)
        .where(AssetStatusHistory.asset_id == s["id"]["TENT-001"])
        .order_by(AssetStatusHistory.id.desc())
    ).first()
    assert (last.before_status, last.after_status, last.reason) == (
        "under_repair",
        "normal",
        "Pole replaced",
    )
    assert last.actor_id == s["operator"].id


def test_retiring_stays_open_but_unretiring_needs_an_inspection(client, db, s):
    assert _set(client, db, s, "TENT-001", "retired").status_code == 200
    assert _set(client, db, s, "TENT-001", "normal").status_code == 422
    assert _set(client, db, s, "TENT-001", "normal", inspected=True).status_code == 200
