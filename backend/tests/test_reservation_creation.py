"""L6 creation tests using committed fixtures and independent PostgreSQL sessions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta, timezone
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.auth.models import AccountState, User
from app.catalog.models import Asset, AssetOperatingStatus, Category, ItemType, LendingTarget
from app.core.time import KST
from app.loans import service as loans
from app.loans.models import LoanEvent
from app.loans.state import TransactionStatus as Status
from app.notifications.models import EmailOutbox
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from app.orgs.schemas import Counter, LendingPolicy
from app.reservations import creation
from app.reservations.models import Reservation, ReservationAsset

START = datetime(2026, 12, 2, 12, tzinfo=KST)
END = START + timedelta(hours=2)
NOW = START - timedelta(hours=2)


@pytest.fixture
def intake(engine, monkeypatch):
    tag = uuid4().hex[:12]
    with Session(engine, expire_on_commit=False) as db, db.begin():
        applicant, operator = [
            User(
                name=role,
                email=f"{role}-{tag}@kaist.ac.kr",
                student_id=f"{role[0]}-{tag}",
                password_hash="unused",
            )
            for role in ("applicant", "operator")
        ]
        provider = Organization(kind=OrgKind.PROVIDER, name="Provider", is_public=True)
        borrower = Organization(kind=OrgKind.GROUP, name="Borrower")
        second_borrower = Organization(kind=OrgKind.PERSONAL, name="Other borrower")
        db.add_all([applicant, operator, provider, borrower, second_borrower])
        db.flush()
        db.add_all(
            [
                Membership(user_id=applicant.id, organization_id=borrower.id, role=Role.EDITOR),
                Membership(
                    user_id=applicant.id, organization_id=second_borrower.id, role=Role.OWNER
                ),
                Membership(
                    user_id=operator.id, organization_id=provider.id, role=Role.PROVIDER_OPERATOR
                ),
            ]
        )
        category = Category(provider_id=provider.id, name="Equipment")
        db.add(category)
        db.flush()
        items = [
            ItemType(
                provider_id=provider.id,
                category_id=category.id,
                name=name,
                description="Reservation creation test item",
                lending_target=LendingTarget.BOTH,
                is_public=True,
            )
            for name in ("Tent", "Chair")
        ]
        db.add_all(items)
        db.flush()
        assets = [
            Asset(provider_id=provider.id, item_type_id=item.id, asset_number=f"A-{i}")
            for i, item in enumerate(items)
        ]
        db.add_all(assets)
        db.flush()
    data = {
        "provider": provider.id,
        "org": borrower.id,
        "second_org": second_borrower.id,
        "operator": operator.id,
        "applicant": applicant.id,
        "items": [item.id for item in items],
        "assets": [asset.id for asset in assets],
        "policy": LendingPolicy(
            provider_id=provider.id,
            version=4,
            max_active_reservations_per_org=1,
            max_quantity_per_reservation=2,
            operating_weekdays=(0, 1, 2, 3, 4),
            opening_time=time(12),
            closing_time=time(18),
            counter=Counter(place_name="Counter", location_guidance="First floor"),
        ),
        "request": dict(
            borrower_org_id=borrower.id,
            applicant_id=applicant.id,
            item_type_id=items[0].id,
            quantity=1,
            start_at=START,
            end_at=END,
            purpose="  Club trip  ",
            idempotency_key="key-1",
        ),
    }
    monkeypatch.setattr(creation, "get_lending_policy", lambda _db, _provider_id: data["policy"])
    monkeypatch.setattr(creation, "utcnow", lambda: NOW)
    yield data
    with engine.begin() as conn:
        reservations = select(Reservation.id).where(Reservation.provider_id == provider.id)
        conn.execute(delete(LoanEvent).where(LoanEvent.reservation_id.in_(reservations)))
        conn.execute(
            delete(ReservationAsset).where(ReservationAsset.reservation_id.in_(reservations))
        )
        conn.execute(delete(Reservation).where(Reservation.provider_id == provider.id))
        conn.execute(delete(Asset).where(Asset.provider_id == provider.id))
        conn.execute(delete(ItemType).where(ItemType.provider_id == provider.id))
        conn.execute(delete(Category).where(Category.provider_id == provider.id))
        conn.execute(
            delete(Organization).where(
                Organization.id.in_((provider.id, borrower.id, second_borrower.id))
            )
        )
        conn.execute(delete(EmailOutbox).where(EmailOutbox.to_email == applicant.email))
        conn.execute(delete(User).where(User.id.in_((applicant.id, operator.id))))


def _create(engine, intake, **changes):
    with Session(engine) as db, db.begin():
        return creation.create_reservation(db, **(intake["request"] | changes))


def _rows(db, intake):
    return db.scalars(
        select(Reservation).where(Reservation.provider_id == intake["provider"])
    ).all()


def test_creates_complete_assignment_and_receipt_in_existing_transaction(engine, intake):
    with Session(engine) as db, db.begin():
        extra = Asset(
            provider_id=intake["provider"], item_type_id=intake["items"][0], asset_number="extra"
        )
        db.add(extra)
    with Session(engine) as db:
        assert db.get(User, intake["applicant"]) is not None
        assert db.in_transaction()
        result = creation.create_reservation(db, **(intake["request"] | {"quantity": 2}))
        with Session(engine) as observer:
            assert not _rows(observer, intake)
        db.commit()
    with Session(engine) as db:
        (row,) = _rows(db, intake)
        assert row.creation_receipt == {
            "version": 1,
            "receipt": result.receipt.model_dump(mode="json"),
        }
        assert not result.replayed
        assert row.purpose == "Club trip"
        assert row.person_in_charge_id == intake["applicant"]
        assert row.policy_snapshot == intake["policy"].model_dump(mode="json")
        assert row.counter_snapshot == {"place_name": "Counter", "location_guidance": "First floor"}
        assert (row.provider_name_snapshot, row.item_name_snapshot) == ("Provider", "Tent")
        assert (row.status, row.created_at, row.approval_deadline, row.pickup_deadline) == (
            Status.PENDING_APPROVAL,
            NOW,
            START,
            START + timedelta(hours=1),
        )
        rows = db.scalars(
            select(ReservationAsset).where(ReservationAsset.reservation_id == row.id)
        ).all()
        assert len(rows) == 2
        assert len({assignment.asset_id for assignment in rows}) == 2
        assert all(
            (assignment.blocked_from, assignment.blocked_until, assignment.released_at)
            == (START, END + timedelta(hours=1), None)
            for assignment in rows
        )


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"purpose": " "}, "invalid_purpose"),
        ({"purpose": "x" * 501}, "invalid_purpose"),
        ({"quantity": 0}, "invalid_quantity"),
        ({"quantity": 3}, "invalid_quantity"),
        ({"quantity": 2}, "insufficient_availability"),
        ({"idempotency_key": ""}, "invalid_idempotency_key"),
        ({"start_at": START.replace(tzinfo=None)}, "invalid_period"),
        ({"end_at": END + timedelta(minutes=1)}, "invalid_period"),
        ({"start_at": END}, "invalid_period"),
        ({"item_type_id": -1}, "not_found"),
        ({"borrower_org_id": -1}, "not_found"),
    ],
)
def test_rejects_invalid_request_without_rows(engine, intake, changes, code):
    with pytest.raises(creation.ReservationCreationError) as error:
        _create(engine, intake, **changes)
    assert error.value.code == code
    with Session(engine) as db:
        assert not _rows(db, intake)


@pytest.mark.parametrize(
    ("condition", "code"),
    [
        ("viewer", "forbidden"),
        ("nonmember", "not_found"),
        ("inactive_applicant", "unauthenticated"),
        ("inactive_borrower", "not_found"),
        ("private_item", "not_found"),
        ("private_provider", "not_found"),
        ("terminated_provider", "not_found"),
        ("wrong_target", "lending_target_mismatch"),
        ("party_operator", "no_eligible_operator"),
        ("inactive_operator", "no_eligible_operator"),
        ("no_counter", "counter_incomplete"),
        ("blank_counter", "counter_incomplete"),
        ("closure", "invalid_period"),
        ("under_repair", "insufficient_availability"),
    ],
)
def test_revalidates_current_eligibility(engine, intake, condition, code):
    with Session(engine) as db, db.begin():
        member = db.scalar(select(Membership).where(Membership.organization_id == intake["org"]))
        item = db.get(ItemType, intake["items"][0])
        provider = db.get(Organization, intake["provider"])
        if condition == "viewer":
            member.role = Role.VIEWER
        elif condition == "nonmember":
            db.delete(member)
        elif condition in {"inactive_applicant", "inactive_operator"}:
            key = condition.removeprefix("inactive_")
            db.get(User, intake[key]).account_state = AccountState.WITHDRAWAL_PENDING
        elif condition == "inactive_borrower":
            db.get(Organization, intake["org"]).status = OrgStatus.TERMINATED
        elif condition == "private_item":
            item.is_public = False
        elif condition == "private_provider":
            provider.is_public = False
        elif condition == "terminated_provider":
            provider.status = OrgStatus.TERMINATED
        elif condition == "wrong_target":
            item.lending_target = LendingTarget.INDIVIDUALS_ONLY
        elif condition == "party_operator":
            db.add(
                Membership(
                    user_id=intake["operator"], organization_id=intake["org"], role=Role.VIEWER
                )
            )
        elif condition == "under_repair":
            db.get(Asset, intake["assets"][0]).operating_status = AssetOperatingStatus.UNDER_REPAIR
    if condition == "no_counter":
        intake["policy"] = intake["policy"].model_copy(update={"counter": None})
    elif condition == "blank_counter":
        intake["policy"] = intake["policy"].model_copy(
            update={"counter": Counter(place_name=" ", location_guidance="First floor")}
        )
    elif condition == "closure":
        intake["policy"] = intake["policy"].model_copy(update={"closure_dates": (START.date(),)})
    with pytest.raises(creation.ReservationCreationError) as error:
        _create(engine, intake)
    assert error.value.code == code
    with Session(engine) as db:
        assert not _rows(db, intake)


def test_replay_uses_saved_fields_after_lifecycle_changes(engine, intake):
    original = _create(engine, intake)
    with Session(engine) as db, db.begin():
        row = db.get(Reservation, original.receipt.id)
        row.status = Status.ON_LOAN
        row.end_at += timedelta(hours=1)
        row.pickup_deadline += timedelta(minutes=30)
        row.purpose = "Corrected purpose"
        db.get(Organization, intake["provider"]).is_public = False
    zone = timezone(timedelta(hours=-5))
    replay = _create(engine, intake, start_at=START.astimezone(zone), end_at=END.astimezone(UTC))
    assert replay.replayed and replay.receipt == original.receipt
    with pytest.raises(creation.ReservationCreationError, match="different request") as error:
        _create(engine, intake, end_at=END + timedelta(hours=1))
    assert error.value.code == "idempotency_conflict"
    with Session(engine) as db, db.begin():
        db.scalar(
            select(Membership).where(Membership.organization_id == intake["org"])
        ).role = Role.VIEWER
    with pytest.raises(creation.ReservationCreationError) as error:
        _create(engine, intake)
    assert error.value.code == "forbidden"


@pytest.mark.parametrize("snapshot", [None, {"version": 2}, {"version": 1, "receipt": {}}])
def test_legacy_or_unreadable_receipt_fails_closed(engine, intake, snapshot):
    first = _create(engine, intake)
    with Session(engine) as db, db.begin():
        db.get(Reservation, first.receipt.id).creation_receipt = snapshot
    with pytest.raises(creation.ReservationCreationError) as error:
        _create(engine, intake)
    assert error.value.code == "idempotency_receipt_unavailable"
    with Session(engine) as db:
        assert len(_rows(db, intake)) == 1


@pytest.mark.parametrize("status", [Status.PENDING_APPROVAL, Status.CONFIRMED])
def test_logical_expiration_releases_availability_and_cap(engine, intake, status):
    first = _create(engine, intake)
    with Session(engine) as db, db.begin():
        row = db.get(Reservation, first.receipt.id)
        row.status = status
        if status == Status.PENDING_APPROVAL:
            row.approval_deadline = NOW
        else:
            row.pickup_deadline = NOW
    second = _create(engine, intake, idempotency_key="next")
    assert second.receipt.id != first.receipt.id
    with Session(engine) as db:
        assert db.get(Reservation, first.receipt.id).status == status
        assert db.get(ReservationAsset, (first.receipt.id, intake["assets"][0])).released_at is None


@pytest.mark.parametrize(
    "status", [Status.ON_LOAN, Status.PARTIALLY_RETURNED, Status.AWAITING_INSPECTION]
)
def test_unresolved_loans_count_toward_cross_item_cap(engine, intake, status):
    first = _create(engine, intake)
    with Session(engine) as db, db.begin():
        db.get(Reservation, first.receipt.id).status = status
    with pytest.raises(creation.ReservationCreationError) as error:
        _create(engine, intake, item_type_id=intake["items"][1], idempotency_key="next")
    assert error.value.code == "active_limit_reached"


@pytest.mark.parametrize("kind", ["last_unit", "cap", "retry", "conflicting_retry"])
def test_concurrent_creation(engine, intake, kind):
    first, second = {}, {}
    if kind == "last_unit":
        second["borrower_org_id"] = intake["second_org"]
    elif kind == "cap":
        second = {"item_type_id": intake["items"][1], "idempotency_key": "another"}
    elif kind == "conflicting_retry":
        second["purpose"] = "Different purpose"
    gate = Barrier(3)
    pids = []

    def worker(changes):
        with engine.connect() as conn, Session(conn) as db:
            pids.append(db.scalar(text("SELECT pg_backend_pid()")))
            db.rollback()
            gate.wait(timeout=10)
            try:
                result = creation.create_reservation(db, **(intake["request"] | changes))
                db.commit()
                return result
            except creation.ReservationCreationError as exc:
                db.rollback()
                return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        with Session(engine) as blocker:
            if kind == "last_unit":
                blocker.execute(
                    select(Asset.id).where(Asset.id == intake["assets"][0]).with_for_update()
                )
            else:
                blocker.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                    {"scope": f"reservations:intake:cap:{intake['org']}:{intake['provider']}"},
                )
            futures = [pool.submit(worker, changes) for changes in (first, second)]
            gate.wait(timeout=10)
            assert len(set(pids)) == 2
            waits = set()
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
                deadline = monotonic() + 8
                while monotonic() < deadline:
                    waits = set(
                        observer.scalars(
                            text(
                                "SELECT pid FROM pg_stat_activity "
                                "WHERE pid IN (:a, :b) AND wait_event_type = 'Lock'"
                            ),
                            {"a": pids[0], "b": pids[1]},
                        )
                    )
                    if waits == set(pids):
                        break
                    sleep(0.02)
            blocker.rollback()
        results = [future.result(timeout=12) for future in futures]
    assert waits == set(pids)
    successes = [result for result in results if isinstance(result, creation.CreationResult)]
    if kind == "retry":
        assert len(successes) == 2
        assert successes[0].receipt == successes[1].receipt
        assert sum(result.replayed for result in successes) == 1
    else:
        assert len(successes) == 1 and not successes[0].replayed
        assert {
            "last_unit": "insufficient_availability",
            "cap": "active_limit_reached",
            "conflicting_retry": "idempotency_conflict",
        }[kind] in results
    with Session(engine) as db:
        (row,) = _rows(db, intake)
        assert (
            len(
                db.scalars(
                    select(ReservationAsset).where(ReservationAsset.reservation_id == row.id)
                ).all()
            )
            == 1
        )


def test_assignment_failure_rolls_back_reservation_and_receipt(engine, intake):
    # An isolated PostgreSQL constraint rejects the second selected unit.
    with Session(engine) as db, db.begin():
        db.get(Asset, intake["assets"][1]).item_type_id = intake["items"][0]
        db.execute(
            text(
                f"ALTER TABLE reservation_assets ADD CONSTRAINT l6_test_reject_asset "
                f"CHECK (asset_id <> {intake['assets'][1]})"
            )
        )
    try:
        with pytest.raises(IntegrityError, match="l6_test_reject_asset"):
            _create(engine, intake, quantity=2)
        with Session(engine) as db:
            assert not _rows(db, intake)
            assert not db.scalars(
                select(ReservationAsset).where(ReservationAsset.asset_id.in_(intake["assets"]))
            ).all()
    finally:
        with engine.begin() as conn:
            conn.execute(
                text("ALTER TABLE reservation_assets DROP CONSTRAINT l6_test_reject_asset")
            )
    assert not _create(engine, intake, quantity=2).replayed


def _wait_for_blocker(engine, pid, blocker_pid):
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
        deadline = monotonic() + 8
        while monotonic() < deadline:
            if blocker_pid in observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": pid}):
                return
            sleep(0.02)
    pytest.fail(f"PostgreSQL session {pid} did not wait for {blocker_pid}")


@pytest.mark.parametrize("action", ["approval", "pickup"])
@pytest.mark.parametrize("resource", ["inventory", "cap"])
@pytest.mark.parametrize("winner", ["operator", "intake"])
def test_intake_serializes_deadline_with_lifecycle(
    engine, intake, monkeypatch, action, resource, winner
):
    first = _create(engine, intake).receipt
    asset_id = intake["assets"][0]
    pickup = action == "pickup"
    deadline = first.pickup_deadline if pickup else START - timedelta(hours=1)
    pre_deadline = deadline - timedelta(seconds=1)
    new_start = deadline + timedelta(hours=1)
    with Session(engine) as db, db.begin():
        row = db.get(Reservation, first.id)
        if pickup:
            row.status = Status.CONFIRMED
        else:
            row.approval_deadline = deadline
    monkeypatch.setattr(loans, "get_lending_policy", lambda _db, _id: intake["policy"])
    monkeypatch.setattr(creation, "utcnow", lambda: deadline)
    request = intake["request"] | {
        "idempotency_key": "deadline-race",
        "start_at": new_start,
        "end_at": new_start + timedelta(hours=1),
    }
    if resource == "inventory":
        request["borrower_org_id"] = intake["second_org"]
    else:
        request["item_type_id"] = intake["items"][1]
    pids = Queue()

    def transition(db, at):
        row = loans.get_for_provider(db, intake["provider"], first.id)
        if pickup:
            loans.hand_over(db, row, intake["operator"], intake["applicant"], {asset_id}, "", at())
        else:
            loans.approve(db, row, intake["operator"], at())
        db.flush()

    def competing_session():
        try:
            with Session(engine) as db, db.begin():
                if winner == "operator":
                    # Keep strong references to both pre-transition objects in the identity map.
                    row = db.get(Reservation, first.id)
                    assignment = db.get(ReservationAsset, (first.id, asset_id))
                    assert row.status == (Status.CONFIRMED if pickup else Status.PENDING_APPROVAL)
                    assert assignment.asset_state is None
                pids.put(db.scalar(text("SELECT pg_backend_pid()")))
                if winner == "intake":
                    transition(db, lambda: deadline)
                else:
                    creation.create_reservation(db, **request)
        except creation.ReservationCreationError as exc:
            return exc.code
        except HTTPException as exc:
            assert exc.status_code == 409
            return exc.detail
        return None

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker_pid = db.scalar(text("SELECT pg_backend_pid()"))
            if winner == "operator":
                transition(db, lambda: pre_deadline)
            else:
                assert not creation.create_reservation(db, **request).replayed
            future = pool.submit(competing_session)
            _wait_for_blocker(engine, pids.get(timeout=8), blocker_pid)
        result = future.result(timeout=12)

    with Session(engine) as db:
        rows = _rows(db, intake)
        original = db.get(Reservation, first.id)
        if winner == "operator":
            assert result == (
                "active_limit_reached" if resource == "cap" else "insufficient_availability"
            )
            assert len(rows) == 1
            assert original.status == (Status.ON_LOAN if pickup else Status.CONFIRMED)
        else:
            expected_error = "window closed" if pickup else "approval deadline"
            assert expected_error in result
            assert len(rows) == 2
            assert original.status == (Status.CONFIRMED if pickup else Status.PENDING_APPROVAL)
            new_reservation = next(row for row in rows if row.id != first.id)
            expected_asset = intake["assets"][1] if resource == "cap" else asset_id
            assert db.get(ReservationAsset, (new_reservation.id, expected_asset)) is not None


@pytest.mark.parametrize("start_still_valid", [True, False])
def test_intake_reads_clock_after_waiting_for_asset(engine, intake, monkeypatch, start_still_valid):
    first = _create(engine, intake).receipt
    asset_id = intake["assets"][0]
    deadline = START - timedelta(hours=1)
    with Session(engine) as db, db.begin():
        db.get(Reservation, first.id).approval_deadline = deadline
    clock = [deadline - timedelta(seconds=1)]
    monkeypatch.setattr(creation, "utcnow", lambda: clock[0])
    pids = Queue()

    def create_while_asset_locked():
        try:
            with Session(engine) as db, db.begin():
                pids.put(db.scalar(text("SELECT pg_backend_pid()")))
                return creation.create_reservation(
                    db, **(intake["request"] | {"idempotency_key": "after-asset-wait"})
                )
        except creation.ReservationCreationError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db, db.begin():
            blocker_pid = db.scalar(text("SELECT pg_backend_pid()"))
            db.execute(select(Asset.id).where(Asset.id == asset_id).with_for_update())
            future = pool.submit(create_while_asset_locked)
            _wait_for_blocker(engine, pids.get(timeout=8), blocker_pid)
            with Session(engine) as probe, pytest.raises(OperationalError) as locked:
                probe.execute(
                    select(Reservation.id)
                    .where(Reservation.id == first.id)
                    .with_for_update(nowait=True)
                )
            assert locked.value.orig.sqlstate == "55P03"
            clock[0] = deadline if start_still_valid else deadline + timedelta(seconds=1)
        result = future.result(timeout=12)

    if start_still_valid:
        assert result.receipt.created_at == deadline
    else:
        assert result == "invalid_period"


def test_existing_approval_and_pickup_accept_created_reservation(engine, intake, monkeypatch):
    monkeypatch.setattr(loans, "get_lending_policy", lambda _db, _id: intake["policy"])
    first = _create(engine, intake)
    with Session(engine) as db, db.begin():
        row = loans.get_for_provider(db, intake["provider"], first.receipt.id)
        loans.approve(db, row, intake["operator"], NOW)
    with Session(engine) as db, db.begin():
        row = loans.get_for_provider(db, intake["provider"], first.receipt.id)
        loans.hand_over(
            db, row, intake["operator"], intake["applicant"], {intake["assets"][0]}, "", START
        )
        assert row.status == Status.ON_LOAN
    assert _create(engine, intake).receipt == first.receipt
