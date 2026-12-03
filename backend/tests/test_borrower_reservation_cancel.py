"""L7 borrower cancellation contracts and PostgreSQL lifecycle races."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.catalog.models import Asset
from app.loans import service as loans
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import TransactionStatus as Status
from app.notifications.models import EmailOutbox, Notification
from app.orgs.models import Membership, Role
from app.reservations import borrower
from app.reservations.models import Reservation, ReservationAsset
from app.reservations.service import assignment_interval, eligible_asset_ids_by_item_type
from tests.conftest import login
from tests.test_borrower_reservation_reads import scenario as scenario
from tests.test_reservation_creation import NOW, START, _create
from tests.test_reservation_creation import intake as intake
from tests.test_reservation_creation_api import api_client as api_client
from tests.test_reservation_models import reservation_data as reservation_data


def _base(org_id, ref):
    return f"/api/v1/orgs/{org_id}/reservations/{ref}"


def _assign(db, data, row):
    assets = [
        Asset(
            provider_id=data["provider"].id,
            item_type_id=row.item_type_id,
            asset_number=f"Unit-{index}",
        )
        for index in range(row.quantity)
    ]
    db.add_all(assets)
    db.flush()
    start, end = assignment_interval(row.start_at, row.end_at)
    db.add_all(
        ReservationAsset(
            reservation_id=row.id, asset_id=asset.id, blocked_from=start, blocked_until=end
        )
        for asset in assets
    )
    db.flush()
    return {asset.id for asset in assets}


@pytest.mark.parametrize(
    ("role", "status", "use_id"),
    [
        (Role.OWNER, Status.PENDING_APPROVAL, False),
        (Role.ADMIN, Status.CONFIRMED, True),
        (Role.EDITOR, Status.PENDING_APPROVAL, True),
    ],
)
def test_cancellation_releases_units_and_replays_without_duplicate_side_effects(
    client, db, make_user, scenario, role, status, use_id
):
    data, membership, row = scenario
    member = make_user()
    membership.user_id = member.id
    membership.role = role
    row.status = status
    original_receipt = row.creation_receipt.copy()
    asset_ids = _assign(db, data, row)
    login(client, member)
    now = row.created_at
    search = dict(item_type_ids=[row.item_type_id], start=row.start_at, end=row.end_at, at=now)
    assert eligible_asset_ids_by_item_type(db, **search)[row.item_type_id] == set()
    path = _base(data["borrower"].id, row.id if use_id else row.number)
    assert client.get(path).json()["can_cancel"] is True
    first = client.post(path + "/cancel")
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "cancelled"
    assert first.json()["can_cancel"] is False
    replay = client.post(_base(data["borrower"].id, row.number if use_id else row.id) + "/cancel")
    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert client.get(path).json() == first.json()
    assert client.get(path.rsplit("/", 1)[0]).json()["items"][0]["can_cancel"] is False
    assert eligible_asset_ids_by_item_type(db, **search)[row.item_type_id] == asset_ids
    assignments = db.scalars(
        select(ReservationAsset).where(ReservationAsset.reservation_id == row.id)
    ).all()
    assert {assignment.asset_id for assignment in assignments} == asset_ids
    assert all(assignment.released_at == now for assignment in assignments)
    (event,) = db.scalars(select(LoanEvent).where(LoanEvent.reservation_id == row.id)).all()
    assert (event.kind, event.actor_id, event.comment) == (LoanEventKind.CANCELLED, member.id, None)
    (notice,) = db.scalars(
        select(Notification).where(Notification.event_key == f"reservation:{row.id}:cancelled")
    ).all()
    assert (notice.user_id, notice.event_type, notice.link) == (
        row.person_in_charge_id,
        "reservation.cancelled",
        f"/reservations/{row.id}",
    )
    (email,) = db.scalars(select(EmailOutbox).where(EmailOutbox.subject.contains(row.number))).all()
    assert email.to_email == data["applicant"].email
    db.refresh(row)
    assert row.creation_receipt == original_receipt


def test_cancellation_requires_auth_and_borrowing_role(client, db, make_user, scenario):
    data, membership, row = scenario
    path = _base(data["borrower"].id, row.number) + "/cancel"
    assert client.post(path).status_code == 401
    login(client, make_user())
    assert client.post(path).status_code == 404
    login(client, data["applicant"])
    membership.role = Role.VIEWER
    db.flush()
    assert client.post(path).status_code == 403
    membership.role = Role.EDITOR
    db.flush()
    personal_org = db.scalar(
        select(Membership.organization_id).where(
            Membership.user_id == data["applicant"].id,
            Membership.organization_id != membership.organization_id,
        )
    )
    for reference in (row.id, row.number):
        assert client.post(_base(personal_org, reference) + "/cancel").status_code == 404
    assert row.status == Status.PENDING_APPROVAL


@pytest.mark.parametrize(
    ("status", "handover", "code"),
    [
        (Status.PENDING_APPROVAL, False, "approval_deadline_passed"),
        (Status.CONFIRMED, False, "pickup_deadline_passed"),
        (Status.EXPIRED, False, "reservation_expired"),
        (Status.REJECTED, False, "cancellation_not_allowed"),
        (Status.ON_LOAN, False, "already_handed_over"),
        (Status.PARTIALLY_RETURNED, False, "already_handed_over"),
        (Status.AWAITING_INSPECTION, False, "already_handed_over"),
        (Status.RETURNED, False, "already_handed_over"),
        (Status.CLOSED_INCLUDING_LOSS, False, "already_handed_over"),
        (Status.CONFIRMED, True, "already_handed_over"),
    ],
)
def test_cancellation_conflicts_match_read_eligibility(
    client, db, scenario, status, handover, code
):
    data, _, row = scenario
    row.status = status
    row.approval_deadline = row.created_at
    if not handover:
        row.pickup_deadline = row.created_at
    else:
        row.picked_up_at = row.created_at
    _assign(db, data, row)
    login(client, data["applicant"])
    path = _base(data["borrower"].id, row.id)
    assert client.get(path).json()["can_cancel"] is False
    assert client.get(path.rsplit("/", 1)[0]).json()["items"][0]["can_cancel"] is False
    failure = client.post(path + "/cancel")
    assert failure.status_code == 409
    assert failure.json()["detail"]["code"] == code
    if code == "already_handed_over":
        assert "Return items" in failure.json()["detail"]["message"]
    db.refresh(row)
    assert row.status == status
    assert (
        db.scalar(
            select(func.count()).select_from(LoanEvent).where(LoanEvent.reservation_id == row.id)
        )
        == 0
    )
    assert (
        db.scalar(
            select(func.count())
            .select_from(ReservationAsset)
            .where(
                ReservationAsset.reservation_id == row.id, ReservationAsset.released_at.is_not(None)
            )
        )
        == 0
    )


def test_cancellation_rolls_back_status_release_event_and_notification(
    api_client, engine, intake, monkeypatch
):
    result = _create(engine, intake)
    assert api_client.post(f"/api/v1/dev/login-as/{intake['applicant']}").status_code == 200
    notify = borrower.notify

    def fail_after_flush(db, **kwargs):
        notify(db, **kwargs)
        db.flush()
        raise RuntimeError("Simulated failure after enqueueing cancellation")

    monkeypatch.setattr(borrower, "notify", fail_after_flush)
    monkeypatch.setattr(borrower, "utcnow", lambda: NOW)
    assert api_client.post(_base(intake["org"], result.receipt.id) + "/cancel").status_code == 500
    with Session(engine) as db:
        row = db.get(Reservation, result.receipt.id)
        assert row.status == Status.PENDING_APPROVAL
        assert db.get(ReservationAsset, (row.id, intake["assets"][0])).released_at is None
        assert db.scalar(select(LoanEvent.id).where(LoanEvent.reservation_id == row.id)) is None
        assert (
            db.scalar(
                select(Notification.id).where(
                    Notification.event_key == f"reservation:{row.id}:cancelled"
                )
            )
            is None
        )
        assert (
            db.scalar(select(EmailOutbox.id).where(EmailOutbox.subject.contains(row.number)))
            is None
        )


@pytest.mark.parametrize("action", ["approve", "pickup"])
@pytest.mark.parametrize("winner", ["borrower", "operator"])
def test_cancellation_serializes_with_operator_action(engine, intake, monkeypatch, action, winner):
    first = _create(engine, intake)
    reservation_id = first.receipt.id
    now = NOW
    if action == "pickup":
        now = START
        with Session(engine) as db, db.begin():
            db.get(Reservation, reservation_id).status = Status.CONFIRMED
        monkeypatch.setattr(loans, "get_lending_policy", lambda _db, _id: intake["policy"])
    monkeypatch.setattr(borrower, "utcnow", lambda: now)
    pids = Queue()

    def perform(db, actor):
        if actor == "borrower":
            membership = db.scalar(
                select(Membership).where(
                    Membership.organization_id == intake["org"],
                    Membership.user_id == intake["applicant"],
                )
            )
            return borrower.cancel_reservation(db, membership, str(reservation_id)).status
        row = loans.get_for_provider(db, intake["provider"], reservation_id)
        if action == "approve":
            loans.approve(db, row, intake["operator"], now)
        else:
            loans.hand_over(
                db, row, intake["operator"], intake["applicant"], {intake["assets"][0]}, "", now
            )
        return row.status

    def competing_action():
        actor = "operator" if winner == "borrower" else "borrower"
        try:
            with Session(engine) as db, db.begin():
                pids.put(db.scalar(text("SELECT pg_backend_pid()")))
                return perform(db, actor)
        except borrower.CancellationConflict as exc:
            return exc.detail.code
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as first_session, first_session.begin():
            winner_status = perform(first_session, winner)
            future = pool.submit(competing_action)
            pid = pids.get(timeout=10)
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
                until = monotonic() + 8
                while monotonic() < until:
                    waiting = observer.scalar(
                        text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"),
                        {"pid": pid},
                    )
                    if waiting == "Lock":
                        break
                    sleep(0.02)
                else:
                    pytest.fail("The competing PostgreSQL session never waited for the row lock")
        second_status = future.result(timeout=10)

    if winner == "borrower":
        assert winner_status == Status.CANCELLED
        assert second_status == 409
    elif action == "approve":
        assert winner_status == Status.CONFIRMED
        assert second_status == Status.CANCELLED
    else:
        assert winner_status == Status.ON_LOAN
        assert second_status == "already_handed_over"
    with Session(engine) as db:
        persisted = db.get(Reservation, reservation_id)
        assignment = db.get(ReservationAsset, (reservation_id, intake["assets"][0]))
        if action == "pickup" and winner == "operator":
            assert persisted.status == Status.ON_LOAN
            assert assignment.released_at is None
        else:
            assert persisted.status == Status.CANCELLED
            assert assignment.released_at == now
