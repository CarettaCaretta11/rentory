"""L6 creation in the caller's READ COMMITTED transaction.

Intake locks live pre-pickup holds before assets, matching lifecycle writers that
lock the reservation before checking deadlines or modifying assignments.
Policy writers must lock the provider row before publishing child policy/counter changes.
Membership writers and operations that reopen active transactions need their own agreed
coordination with intake; the current save-time checks do not lock those writers out.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from sqlalchemy import and_, exists, func, or_, select, text
from sqlalchemy.orm import Session, aliased

from app.auth.models import AccountState, User
from app.catalog.models import Asset, AssetOperatingStatus, ItemType, LendingTarget
from app.core.time import utcnow
from app.loans.state import TransactionStatus
from app.orgs.models import CAN_BORROW, PROVIDER_ROLES, Membership, Organization, OrgKind, OrgStatus
from app.orgs.schemas import Counter, LendingPolicy
from app.orgs.service import get_lending_policy
from app.reservations.models import Reservation, ReservationAsset
from app.reservations.policy import reservation_deadlines, validate_reservation_period
from app.reservations.service import assignment_interval, eligible_asset_ids_by_item_type


class ReservationCreationError(ValueError):
    def __init__(self, code: str, message: str, *, field: str | None = None):
        super().__init__(message)
        self.code = code
        self.field = field


class CreationReceipt(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    number: str
    borrower_org_id: int
    provider_id: int
    provider_name: str
    item_type_id: int
    item_name: str
    quantity: int
    start_at: AwareDatetime
    end_at: AwareDatetime
    purpose: str
    created_at: AwareDatetime
    initial_status: Literal["pending_approval"]
    approval_deadline: AwareDatetime
    pickup_deadline: AwareDatetime
    policy_version: int
    counter: Counter


@dataclass(frozen=True)
class CreationResult:
    receipt: CreationReceipt
    replayed: bool


def _lock_scope(db: Session, scope: str) -> None:
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
        {"scope": scope},
    )


def _borrower_kind(db: Session, org_id: int, applicant_id: int) -> OrgKind:
    if db.scalar(select(User.account_state).where(User.id == applicant_id)) != AccountState.ACTIVE:
        raise ReservationCreationError("unauthenticated", "An active account is required")
    membership = db.execute(
        select(Organization.kind, Membership.role)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(
            Organization.id == org_id,
            Organization.status == OrgStatus.ACTIVE,
            Organization.kind.in_((OrgKind.PERSONAL, OrgKind.GROUP)),
            Membership.user_id == applicant_id,
        )
    ).one_or_none()
    if membership is None:
        raise ReservationCreationError("not_found", "Borrower organization not found")
    kind, role = membership
    if role not in CAN_BORROW:
        raise ReservationCreationError("forbidden", "Insufficient borrowing permission")
    return kind


def _has_eligible_operator(db: Session, provider_id: int, borrower_org_id: int) -> bool:
    borrower_membership = aliased(Membership)
    return bool(
        db.scalar(
            select(
                exists(
                    select(Membership.id)
                    .join(User, User.id == Membership.user_id)
                    .where(
                        Membership.organization_id == provider_id,
                        Membership.role.in_(PROVIDER_ROLES),
                        User.account_state == AccountState.ACTIVE,
                        ~exists().where(
                            borrower_membership.organization_id == borrower_org_id,
                            borrower_membership.user_id == Membership.user_id,
                        ),
                    )
                )
            )
        )
    )


def _active_count(db: Session, org_id: int, provider_id: int, at: datetime) -> int:
    # BR-RES-04: intake ignores logically expired unpicked holds even before M7 updates them.
    has_handover = or_(
        Reservation.picked_up_at.is_not(None),
        exists().where(
            ReservationAsset.reservation_id == Reservation.id,
            ReservationAsset.asset_state.is_not(None),
        ),
    )
    return db.execute(
        select(func.count())
        .select_from(Reservation)
        .where(
            Reservation.borrower_org_id == org_id,
            Reservation.provider_id == provider_id,
            or_(
                Reservation.status.in_(
                    (
                        TransactionStatus.ON_LOAN,
                        TransactionStatus.PARTIALLY_RETURNED,
                        TransactionStatus.AWAITING_INSPECTION,
                    )
                ),
                and_(
                    Reservation.status == TransactionStatus.PENDING_APPROVAL,
                    or_(Reservation.approval_deadline > at, has_handover),
                ),
                and_(
                    Reservation.status == TransactionStatus.CONFIRMED,
                    or_(Reservation.pickup_deadline > at, has_handover),
                ),
            ),
        )
    ).scalar_one()


def _lock_pre_pickup_holds(
    db: Session, borrower_org_id: int, provider_id: int, item_type_id: int
) -> None:
    """Serialize logical expiry with approval and handover, even across items for the cap."""
    holds_item_asset = (
        select(ReservationAsset.reservation_id)
        .join(Asset, Asset.id == ReservationAsset.asset_id)
        .where(
            ReservationAsset.reservation_id == Reservation.id,
            ReservationAsset.released_at.is_(None),
            Asset.item_type_id == item_type_id,
        )
        .exists()
    )
    db.scalars(
        select(Reservation.id)
        .where(
            Reservation.status.in_(
                (TransactionStatus.PENDING_APPROVAL, TransactionStatus.CONFIRMED)
            ),
            or_(
                and_(
                    Reservation.borrower_org_id == borrower_org_id,
                    Reservation.provider_id == provider_id,
                ),
                holds_item_asset,
            ),
        )
        .order_by(Reservation.id)
        .with_for_update(of=Reservation)
    ).all()


def _load_receipt(snapshot: object) -> CreationReceipt:
    version = snapshot.get("version") if isinstance(snapshot, dict) else None
    if isinstance(snapshot, dict) and type(version) is int and version == 1:
        try:
            return CreationReceipt.model_validate(snapshot.get("receipt"))
        except ValidationError:
            pass
    raise ReservationCreationError(
        "idempotency_receipt_unavailable", "The original creation receipt is unavailable"
    )


def is_public_reservation_item(provider: Organization, item: ItemType) -> bool:
    return (
        provider.kind == OrgKind.PROVIDER
        and provider.status == OrgStatus.ACTIVE
        and provider.is_public
        and item.is_public
    )


def current_policy_and_counter(db: Session, provider_id: int) -> tuple[LendingPolicy, Counter]:
    try:
        policy = get_lending_policy(db, provider_id)
    except LookupError as exc:
        raise ReservationCreationError("not_found", "Item not found") from exc
    counter = policy.counter
    if counter is None or not (
        counter.place_name.strip()
        and len(counter.place_name) <= 100
        and counter.location_guidance.strip()
        and len(counter.location_guidance) <= 200
    ):
        raise ReservationCreationError(
            "counter_incomplete", "Provider counter information is incomplete"
        )
    return policy, counter


def create_reservation(
    db: Session,
    *,
    borrower_org_id: int,
    applicant_id: int,
    item_type_id: int,
    quantity: int,
    start_at: datetime,
    end_at: datetime,
    purpose: str,
    idempotency_key: str,
) -> CreationResult:
    """Flush a new reservation or replay its immutable receipt. Caller commits or rolls back."""
    purpose = purpose.strip()
    if not 1 <= len(purpose) <= 500:
        raise ReservationCreationError(
            "invalid_purpose", "Purpose must be 1–500 characters", field="purpose"
        )
    if type(quantity) is not int or quantity < 1:
        raise ReservationCreationError(
            "invalid_quantity", "Quantity must be a positive integer", field="quantity"
        )
    if not 1 <= len(idempotency_key) <= 128 or not all(
        33 <= ord(character) <= 126 for character in idempotency_key
    ):
        raise ReservationCreationError(
            "invalid_idempotency_key", "Use 1–128 visible ASCII characters"
        )
    if start_at.utcoffset() is None or end_at.utcoffset() is None:
        raise ReservationCreationError("invalid_period", "Reservation times must be timezone-aware")
    start, end = start_at.astimezone(UTC), end_at.astimezone(UTC)

    _borrower_kind(db, borrower_org_id, applicant_id)
    _lock_scope(db, f"reservations:intake:key:{borrower_org_id}:{applicant_id}:{idempotency_key}")
    existing = db.execute(
        select(Reservation.creation_receipt).where(
            Reservation.borrower_org_id == borrower_org_id,
            Reservation.applicant_id == applicant_id,
            Reservation.idempotency_key == idempotency_key,
        )
    ).one_or_none()
    if existing is not None:
        _borrower_kind(db, borrower_org_id, applicant_id)
        receipt = _load_receipt(existing[0])
        original = (
            receipt.item_type_id,
            receipt.quantity,
            receipt.start_at,
            receipt.end_at,
            receipt.purpose,
        )
        if original != (item_type_id, quantity, start, end, purpose):
            raise ReservationCreationError(
                "idempotency_conflict", "This key was used for a different request"
            )
        return CreationResult(receipt=receipt, replayed=True)

    provider_id = db.scalar(select(ItemType.provider_id).where(ItemType.id == item_type_id))
    if provider_id is None:
        raise ReservationCreationError("not_found", "Item not found")
    _lock_scope(db, f"reservations:intake:cap:{borrower_org_id}:{provider_id}")
    provider = db.scalar(
        select(Organization)
        .where(Organization.id == provider_id)
        .with_for_update(read=True, of=Organization)
        .execution_options(populate_existing=True)
    )
    item = db.scalar(
        select(ItemType)
        .where(ItemType.id == item_type_id, ItemType.provider_id == provider_id)
        # Serialize same-item intake before discovering holds, including new assignments.
        .with_for_update(key_share=True, of=ItemType)
        .execution_options(populate_existing=True)
    )
    if provider is None or item is None or not is_public_reservation_item(provider, item):
        raise ReservationCreationError("not_found", "Item not found")

    # No deadline filter: a hold can expire while intake waits for an asset lock.
    _lock_pre_pickup_holds(db, borrower_org_id, provider_id, item_type_id)
    locked_ids = db.scalars(
        select(Asset.id)
        .where(
            Asset.item_type_id == item_type_id,
            Asset.operating_status == AssetOperatingStatus.NORMAL,
        )
        .order_by(Asset.id)
        .with_for_update(of=Asset)
    ).all()
    now = utcnow()
    kind = _borrower_kind(db, borrower_org_id, applicant_id)
    if (item.lending_target == LendingTarget.INDIVIDUALS_ONLY and kind != OrgKind.PERSONAL) or (
        item.lending_target == LendingTarget.ORGANIZATIONS_ONLY and kind != OrgKind.GROUP
    ):
        raise ReservationCreationError(
            "lending_target_mismatch", "Item is not offered to this borrower"
        )
    if not _has_eligible_operator(db, provider_id, borrower_org_id):
        raise ReservationCreationError(
            "no_eligible_operator", "No eligible non-party provider operator"
        )
    policy, counter = current_policy_and_counter(db, provider_id)
    try:
        validate_reservation_period(policy, start_at=start, end_at=end, now=now)
    except ValueError as exc:
        raise ReservationCreationError("invalid_period", str(exc)) from exc
    if quantity > policy.max_quantity_per_reservation:
        raise ReservationCreationError(
            "invalid_quantity", "Quantity exceeds the provider policy", field="quantity"
        )
    active_count = _active_count(db, borrower_org_id, provider_id, now)
    if active_count >= policy.max_active_reservations_per_org:
        raise ReservationCreationError("active_limit_reached", "Active reservation limit reached")
    eligible = eligible_asset_ids_by_item_type(
        db,
        item_type_ids=[item_type_id],
        start=start,
        end=end,
        candidate_asset_ids=locked_ids,
        at=now,
        refresh_loaded=True,
    )[item_type_id]
    if len(eligible) < quantity:
        raise ReservationCreationError("insufficient_availability", "Insufficient available units")

    deadlines = reservation_deadlines(policy, created_at=now, start_at=start, end_at=end)
    reservation_id = db.execute(
        text("SELECT nextval(pg_get_serial_sequence('reservations', 'id'))")
    ).scalar_one()
    receipt = CreationReceipt(
        id=reservation_id,
        number=f"R-{reservation_id:08d}",
        borrower_org_id=borrower_org_id,
        provider_id=provider_id,
        provider_name=provider.name,
        item_type_id=item_type_id,
        item_name=item.name,
        quantity=quantity,
        start_at=start,
        end_at=end,
        purpose=purpose,
        created_at=now,
        initial_status="pending_approval",
        approval_deadline=deadlines.approval_deadline.astimezone(UTC),
        pickup_deadline=deadlines.pickup_deadline.astimezone(UTC),
        policy_version=policy.version,
        counter=counter,
    )
    db.add(
        Reservation(
            id=receipt.id,
            number=receipt.number,
            borrower_org_id=borrower_org_id,
            applicant_id=applicant_id,
            person_in_charge_id=applicant_id,
            provider_id=provider_id,
            provider_name_snapshot=receipt.provider_name,
            item_type_id=item_type_id,
            item_name_snapshot=receipt.item_name,
            quantity=quantity,
            start_at=start,
            end_at=end,
            purpose=purpose,
            created_at=now,
            status=TransactionStatus.PENDING_APPROVAL,
            approval_deadline=receipt.approval_deadline,
            pickup_deadline=receipt.pickup_deadline,
            policy_version=policy.version,
            policy_snapshot=policy.model_dump(mode="json"),
            counter_snapshot=counter.model_dump(mode="json"),
            idempotency_key=idempotency_key,
            creation_receipt={"version": 1, "receipt": receipt.model_dump(mode="json")},
        )
    )
    db.flush()
    blocked_from, blocked_until = assignment_interval(start, end)
    db.add_all(
        ReservationAsset(
            reservation_id=reservation_id,
            asset_id=asset_id,
            blocked_from=blocked_from,
            blocked_until=blocked_until,
        )
        for asset_id in sorted(eligible)[:quantity]
    )
    db.flush()
    return CreationResult(receipt=receipt, replayed=False)
