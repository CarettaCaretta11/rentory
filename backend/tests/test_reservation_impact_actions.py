from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from queue import Queue

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.models import User
from app.catalog.models import Asset, AssetOperatingStatus, ItemType
from app.core.time import to_kst
from app.loans import extensions, jobs, returns
from app.loans import service as loans
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import AssetProgress, TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Membership, Organization, ProviderClosureDay, Role
from app.orgs.provider_settings import add_closure_day
from app.reservations import borrower, impact_actions
from app.reservations.creation import ReservationCreationError, create_reservation
from app.reservations.impact_schemas import OperatorCancellationIn
from app.reservations.models import InspectionResult, Reservation, ReservationAsset
from app.reservations.service import assignment_interval
from tests.conftest import login
from tests.test_loans_pickup import NOW
from tests.test_loans_pickup import s as s
from tests.test_loans_review import _join, _url
from tests.test_reservation_creation import NOW as INTAKE_NOW
from tests.test_reservation_creation import _create, _wait_for_blocker
from tests.test_reservation_creation import intake as intake
from tests.test_reservation_models import _reservation


@pytest.fixture
def damaged(db, s, monkeypatch):
    s["assets"]["TENT-001"].operating_status = AssetOperatingStatus.UNDER_REPAIR
    db.flush()
    monkeypatch.setattr(impact_actions, "utcnow", lambda: NOW)
    return s


def test_impact_reassignment_and_pickup_reuses_released_hold(client, db, damaged):
    r = damaged["r"]
    replaced = damaged["assets"]["TENT-001"]
    spare = damaged["assets"]["TENT-003"]
    view = client.get(_url(damaged, "impact")).json()
    assert view["can_reassign"] and not view["can_cancel_impact"]
    assert (
        client.post(
            _url(damaged, "reassign"), json={"replacement_asset_ids": [spare.id] * 2}
        ).status_code
        == 422
    )
    response = client.post(_url(damaged, "reassign"), json={"replacement_asset_ids": [spare.id]})
    assert response.status_code == 200, response.text
    assert response.json()["warning"] is None
    old = db.get(ReservationAsset, (r.id, replaced.id))
    new = db.get(ReservationAsset, (r.id, spare.id))
    assert old.released_at == NOW and new.released_at is None
    assert (new.blocked_from, new.blocked_until) == (old.blocked_from, old.blocked_until)
    event = db.scalar(select(LoanEvent).where(LoanEvent.kind == LoanEventKind.ASSETS_REASSIGNED))
    assert event.actor_id == damaged["operator"].id and "TENT-001" in event.comment
    assert db.scalar(
        select(Notification).where(Notification.event_type == "reservation.assets_reassigned")
    )
    assert (
        client.post(
            _url(damaged, "reassign"), json={"replacement_asset_ids": [spare.id]}
        ).status_code
        == 409
    )
    # Recovery makes the original unit eligible even though its assignment PK already exists.
    replaced.operating_status = AssetOperatingStatus.NORMAL
    db.flush()
    pickup = client.post(
        _url(damaged, "pickup"),
        json={
            "recipient_id": damaged["applicant"].id,
            "asset_ids": [replaced.id, damaged["assets"]["TENT-002"].id],
            "comment": "Tent repaired",
        },
    )
    assert pickup.status_code == 200, pickup.text
    db.refresh(old)
    assert old.asset_state == AssetProgress.ON_LOAN and old.released_at is None


def test_general_cancellation_is_independent_of_valid_substitute(client, db, damaged):
    reason = "  Borrower called the counter  "
    path = _url(damaged, "cancel")
    assert client.post(path, json={"reason": " "}).status_code == 422
    response = client.post(path, json={"reason": reason, "intent": "impact_resolution"})
    assert (
        response.status_code == 409 and response.json()["detail"]["code"] == "reassignment_required"
    )
    for _ in range(2):
        response = client.post(path, json={"reason": reason})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "cancelled" and response.json()["warning"] is None
    (event,) = db.scalars(select(LoanEvent)).all()
    (notice,) = db.scalars(select(Notification)).all()
    assert (event.kind, event.comment) == (LoanEventKind.CANCELLED, reason.strip())
    assert reason.strip() not in notice.title
    assert all(row.released_at == NOW for row in db.scalars(select(ReservationAsset)))
    operator_history = client.get(_url(damaged, "history")).json()["events"]
    assert operator_history[-1]["comment"] == reason.strip()
    login(client, damaged["applicant"])
    booking = damaged["r"]
    borrower_history = client.get(
        f"/api/v1/orgs/{booking.borrower_org_id}/reservations/{booking.id}/history"
    ).json()["events"]
    assert borrower_history[-1]["kind"] == "cancelled"
    assert borrower_history[-1]["comment"] is None


def test_closure_forbids_reassignment_but_allows_impact_cancellation(client, db, damaged):
    r = damaged["r"]
    db.add(
        ProviderClosureDay(
            provider_id=r.provider_id,
            day=to_kst(r.end_at).date(),
            created_by_id=damaged["operator"].id,
        )
    )
    db.flush()
    view = client.get(_url(damaged, "impact")).json()
    assert view["can_cancel_impact"] and not view["replacement_options"]
    response = client.post(
        _url(damaged, "reassign"),
        json={
            "replacement_asset_ids": [damaged["assets"]["TENT-003"].id],
        },
    )
    assert (
        response.status_code == 409
        and response.json()["detail"]["code"] == "closure_blocks_reassignment"
    )
    response = client.post(
        _url(damaged, "cancel"),
        json={
            "reason": "Counter closed on return day",
            "intent": "impact_resolution",
        },
    )
    assert response.status_code == 200 and response.json()["warning"] is None


def test_provider_scope_and_general_cancellation_without_warning(client, db, s, monkeypatch):
    monkeypatch.setattr(impact_actions, "utcnow", lambda: NOW)
    login(client, s["applicant"])
    path = _url(s, "cancel")
    assert client.post(path, json={"reason": "Counter request"}).status_code == 404
    # This user's borrower membership alone is insufficient. Their provider role, when
    # explicitly granted, remains sufficient for this operation under RES-REQUEST-09.
    _join(db, s["applicant"], s["provider"], Role.PROVIDER_ADMIN)
    assert client.get(_url(s, "impact")).json()["warning"] is None
    response = client.post(path, json={"reason": "Counter request"})
    assert response.status_code == 200


@pytest.mark.parametrize("action", ["reassign", "cancel"])
def test_impact_write_rolls_back_when_notification_fails(client, db, damaged, monkeypatch, action):
    def fail(*args, **kwargs):
        raise RuntimeError("Notification failed")

    monkeypatch.setattr(impact_actions, "notify", fail)
    r = damaged["r"]
    old = damaged["assets"]["TENT-001"].id
    spare = damaged["assets"]["TENT-003"].id
    body = {"replacement_asset_ids": [spare]} if action == "reassign" else {"reason": "Test"}
    with pytest.raises(RuntimeError, match="Notification failed"):
        client.post(_url(damaged, action), json=body)
    assert db.get(Reservation, r.id).status == TransactionStatus.CONFIRMED
    assert db.get(ReservationAsset, (r.id, old)).released_at is None
    assert db.get(ReservationAsset, (r.id, spare)) is None
    assert db.scalars(select(LoanEvent)).all() == []


@pytest.mark.parametrize("first_action", ["pickup", "cancel"])
def test_pickup_and_operator_cancel_serialize(engine, intake, monkeypatch, first_action):
    receipt = _create(engine, intake).receipt
    now = receipt.start_at
    monkeypatch.setattr(impact_actions, "utcnow", lambda: now)
    monkeypatch.setattr(loans, "get_lending_policy", lambda *_: intake["policy"])
    with Session(engine) as db, db.begin():
        db.get(Reservation, receipt.id).status = TransactionStatus.CONFIRMED
    pid = Queue()

    def perform(db, operation):
        if operation == "cancel":
            return impact_actions.cancel(
                db,
                intake["provider"],
                receipt.id,
                intake["operator"],
                OperatorCancellationIn(reason="Operator cancelled"),
            ).status
        r = loans.get_for_provider(db, intake["provider"], receipt.id)
        loans.hand_over(
            db, r, intake["operator"], intake["applicant"], {intake["assets"][0]}, "", now
        )
        return r.status

    def compete():
        try:
            with Session(engine) as db, db.begin():
                old = db.get(Reservation, receipt.id)
                assert old.status == TransactionStatus.CONFIRMED
                pid.put(db.scalar(text("SELECT pg_backend_pid()")))
                perform(db, "cancel" if first_action == "pickup" else "pickup")
        except HTTPException as exc:
            return exc
        pytest.fail("Both incompatible transitions succeeded")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker = db.scalar(text("SELECT pg_backend_pid()"))
            final_status = perform(db, first_action)
            future = pool.submit(compete)
            _wait_for_blocker(engine, pid.get(timeout=8), blocker)
        assert future.result(timeout=10).status_code == 409
    with Session(engine) as db:
        assert db.get(Reservation, receipt.id).status == final_status


@pytest.mark.parametrize("winner", ["intake", "reassign"])
def test_intake_and_reassignment_cannot_take_same_unit(engine, intake, monkeypatch, winner):
    receipt = _create(engine, intake).receipt
    monkeypatch.setattr(impact_actions, "utcnow", lambda: INTAKE_NOW)
    with Session(engine) as db, db.begin():
        old = db.get(Asset, intake["assets"][0])
        old.operating_status = AssetOperatingStatus.UNDER_REPAIR
        spare = Asset(
            provider_id=intake["provider"], item_type_id=old.item_type_id, asset_number="L9-SPARE"
        )
        db.add(spare)
        db.flush()
        spare_id = spare.id
    pid = Queue()

    def perform(db, operation):
        if operation == "intake":
            return create_reservation(
                db,
                **(
                    intake["request"]
                    | {
                        "borrower_org_id": intake["second_org"],
                        "idempotency_key": "l9-concurrent",
                    }
                ),
            ).receipt.id
        impact_actions.reassign(db, intake["provider"], receipt.id, intake["operator"], [spare_id])
        return receipt.id

    def compete():
        try:
            with Session(engine) as db, db.begin():
                pid.put(db.scalar(text("SELECT pg_backend_pid()")))
                return perform(db, "reassign" if winner == "intake" else "intake")
        except HTTPException as exc:
            return exc.detail["code"]
        except ReservationCreationError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker = db.scalar(text("SELECT pg_backend_pid()"))
            assigned = perform(db, winner)
            future = pool.submit(compete)
            _wait_for_blocker(engine, pid.get(timeout=8), blocker)
        expected = "replacement_unavailable" if winner == "intake" else "insufficient_availability"
        assert future.result(timeout=10) == expected
    with Session(engine) as db:
        assert db.get(ReservationAsset, (assigned, spare_id)).released_at is None
        holds = db.scalars(select(ReservationAsset).where(ReservationAsset.asset_id == spare_id))
        assert [hold.reservation_id for hold in holds] == [assigned]


@pytest.mark.parametrize("change", ["closure", "replacement_status", "approval_deadline"])
def test_reassignment_rechecks_after_waiting(engine, intake, monkeypatch, change):
    receipt = _create(engine, intake).receipt
    clock = [INTAKE_NOW]
    monkeypatch.setattr(impact_actions, "utcnow", lambda: clock[0])
    with Session(engine) as db, db.begin():
        old = db.get(Asset, intake["assets"][0])
        old.operating_status = AssetOperatingStatus.UNDER_REPAIR
        spare = Asset(
            provider_id=intake["provider"], item_type_id=old.item_type_id, asset_number="L9-SPARE"
        )
        db.add(spare)
        db.flush()
        spare_id = spare.id
    pid = Queue()

    def compete():
        try:
            with Session(engine) as db, db.begin():
                db.get(Asset, spare_id)
                db.get(Reservation, receipt.id)
                pid.put(db.scalar(text("SELECT pg_backend_pid()")))
                impact_actions.reassign(
                    db,
                    intake["provider"],
                    receipt.id,
                    intake["operator"],
                    [spare_id],
                )
        except HTTPException as exc:
            return exc.detail["code"]
        pytest.fail("Reassignment accepted a stale decision")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker = db.scalar(text("SELECT pg_backend_pid()"))
            if change == "closure":
                operator = db.get(User, intake["operator"])
                add_closure_day(db, intake["provider"], operator, to_kst(receipt.start_at).date())
            else:
                asset = db.scalar(select(Asset).where(Asset.id == spare_id).with_for_update())
                if change == "replacement_status":
                    asset.operating_status = AssetOperatingStatus.LOST
                    db.flush()
            future = pool.submit(compete)
            _wait_for_blocker(engine, pid.get(timeout=8), blocker)
            if change == "approval_deadline":
                clock[0] = receipt.approval_deadline
        assert (
            future.result(timeout=10)
            == {
                "closure": "closure_blocks_reassignment",
                "replacement_status": "replacement_unavailable",
                "approval_deadline": "approval_deadline_passed",
            }[change]
        )
    with Session(engine) as db:
        assert db.get(ReservationAsset, (receipt.id, spare_id)) is None


@pytest.mark.parametrize("first", ["borrower", "operator"])
def test_borrower_and_operator_cancel_share_first_result(engine, intake, monkeypatch, first):
    receipt = _create(engine, intake).receipt
    monkeypatch.setattr(impact_actions, "utcnow", lambda: INTAKE_NOW)
    monkeypatch.setattr(borrower, "utcnow", lambda: INTAKE_NOW)
    pid = Queue()

    def perform(db, operation):
        if operation == "operator":
            return impact_actions.cancel(
                db,
                intake["provider"],
                receipt.id,
                intake["operator"],
                OperatorCancellationIn(reason="Operator reason"),
            ).status
        membership = db.scalar(
            select(Membership).where(
                Membership.organization_id == intake["org"],
                Membership.user_id == intake["applicant"],
            )
        )
        return borrower.cancel_reservation(db, membership, str(receipt.id)).status

    def compete():
        with Session(engine) as db, db.begin():
            pid.put(db.scalar(text("SELECT pg_backend_pid()")))
            return perform(db, "borrower" if first == "operator" else "operator")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker = db.scalar(text("SELECT pg_backend_pid()"))
            assert perform(db, first) == TransactionStatus.CANCELLED
            future = pool.submit(compete)
            _wait_for_blocker(engine, pid.get(timeout=8), blocker)
        assert future.result(timeout=10) == TransactionStatus.CANCELLED
    with Session(engine) as db:
        events = db.scalars(select(LoanEvent).where(LoanEvent.reservation_id == receipt.id)).all()
        assert len(events) == 1
        assert events[0].comment == ("Operator reason" if first == "operator" else None)


def test_cancel_waits_for_expiry(engine, intake, monkeypatch):
    receipt = _create(engine, intake).receipt
    deadline = receipt.approval_deadline
    monkeypatch.setattr(impact_actions, "utcnow", lambda: deadline)
    pid = Queue()

    def compete():
        with pytest.raises(HTTPException) as error, Session(engine) as db, db.begin():
            pid.put(db.scalar(text("SELECT pg_backend_pid()")))
            impact_actions.cancel(
                db,
                intake["provider"],
                receipt.id,
                intake["operator"],
                OperatorCancellationIn(reason="Operator requested cancellation"),
            )
        return error.value.detail["code"]

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker = db.scalar(text("SELECT pg_backend_pid()"))
            assert jobs.expire_reservations(db, deadline) == 1
            future = pool.submit(compete)
            _wait_for_blocker(engine, pid.get(timeout=8), blocker)
        assert future.result(timeout=10) == "reservation_expired"
    with Session(engine) as db:
        events = db.scalars(select(LoanEvent).where(LoanEvent.reservation_id == receipt.id)).all()
        assert [event.kind for event in events] == [LoanEventKind.EXPIRED]


@pytest.mark.parametrize("inspection", [True, False], ids=["inspection", "extension"])
def test_reassignment_waits_for_previous_loan(engine, intake, monkeypatch, inspection):
    receipt = _create(engine, intake).receipt
    now = INTAKE_NOW
    monkeypatch.setattr(impact_actions, "utcnow", lambda: now)
    monkeypatch.setattr(extensions, "get_lending_policy", lambda *_: intake["policy"])
    with Session(engine) as db, db.begin():
        old = db.get(Asset, intake["assets"][0])
        old.operating_status = AssetOperatingStatus.UNDER_REPAIR
        spare = Asset(
            provider_id=intake["provider"],
            item_type_id=old.item_type_id,
            asset_number="L9-SPARE",
        )
        preceding_start = receipt.start_at - timedelta(days=1)
        earlier = _reservation(
            {
                "provider": db.get(Organization, intake["provider"]),
                "borrower": db.get(Organization, intake["second_org"]),
                "item_type": db.get(ItemType, old.item_type_id),
                "applicant": db.get(User, intake["applicant"]),
                "start": preceding_start,
            },
            quantity=1,
            end_at=receipt.start_at - timedelta(hours=1),
            status=TransactionStatus.AWAITING_INSPECTION
            if inspection
            else TransactionStatus.ON_LOAN,
            picked_up_at=preceding_start,
            policy_snapshot=intake["policy"].model_dump(mode="json"),
        )
        db.add_all([spare, earlier])
        db.flush()
        spare_id, earlier_id = spare.id, earlier.id
        start, end = assignment_interval(earlier.start_at, earlier.end_at)
        db.add(
            ReservationAsset(
                reservation_id=earlier_id,
                asset_id=spare_id,
                blocked_from=start,
                blocked_until=end,
                asset_state=AssetProgress.AWAITING_INSPECTION
                if inspection
                else AssetProgress.ON_LOAN,
                collected_at=now - timedelta(hours=1) if inspection else None,
            )
        )
        request_id = None
        if not inspection:
            db.flush()
            request = extensions.request(
                db,
                earlier,
                intake["applicant"],
                receipt.start_at + timedelta(minutes=30),
                now,
            )
            db.flush()
            request_id = request.id
    pid = Queue()

    def compete():
        try:
            with Session(engine) as db, db.begin():
                pid.put(db.scalar(text("SELECT pg_backend_pid()")))
                return impact_actions.reassign(
                    db,
                    intake["provider"],
                    receipt.id,
                    intake["operator"],
                    [spare_id],
                ).warning
        except HTTPException as exc:
            return exc.detail["code"]

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker = db.scalar(text("SELECT pg_backend_pid()"))
            earlier = loans.get_for_provider(db, intake["provider"], earlier_id)
            if inspection:
                returns.inspect(
                    db,
                    earlier,
                    intake["operator"],
                    spare_id,
                    InspectionResult.NORMAL,
                    "",
                    None,
                    "",
                    [],
                    now,
                )
            else:
                extensions.approve(db, earlier, intake["operator"], request_id, now)
                db.flush()
            future = pool.submit(compete)
            _wait_for_blocker(engine, pid.get(timeout=8), blocker)
        assert future.result(timeout=10) == (None if inspection else "replacement_unavailable")
    with Session(engine) as db:
        held = db.get(ReservationAsset, (receipt.id, spare_id))
        assert (held is not None and held.released_at is None) == inspection
