"""Read-only reservation options. Intake rechecks current policy under lock."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import ItemType
from app.core.time import to_kst, utcnow
from app.orgs.models import Organization
from app.reservations.creation import (
    ReservationCreationError,
    current_policy_and_counter,
    is_public_reservation_item,
)
from app.reservations.policy import permissible_end_times
from app.reservations.schemas import (
    ReservationOptions,
    ReservationOptionsQuery,
    ReservationPolicySummary,
    ReservationResource,
)


def reservation_options(db: Session, query: ReservationOptionsQuery) -> ReservationOptions:
    start_at, return_date = query.start_at, query.return_date
    if (start_at is None) != (return_date is None):
        raise ReservationCreationError(
            "invalid_period",
            "Supply start_at and return_date together",
            field="start_at" if start_at is None else "return_date",
        )
    catalog_row = db.execute(
        select(Organization, ItemType)
        .join(ItemType, ItemType.provider_id == Organization.id)
        .where(ItemType.id == query.item_type_id)
    ).one_or_none()
    if catalog_row is None:
        raise ReservationCreationError("not_found", "Item not found")
    provider, item = catalog_row
    if not is_public_reservation_item(provider, item):
        raise ReservationCreationError("not_found", "Item not found")
    policy, counter = current_policy_and_counter(db, provider.id)
    now = to_kst(utcnow())
    ends = []
    if start_at is not None and return_date is not None:
        try:
            ends = permissible_end_times(
                policy, start_at=start_at, return_date=return_date, now=now
            )
        except ValueError as exc:
            raise ReservationCreationError("invalid_period", str(exc), field="start_at") from exc
    return ReservationOptions(
        provider=ReservationResource(id=provider.id, name=provider.name),
        item=ReservationResource(id=item.id, name=item.name),
        counter=counter,
        policy=ReservationPolicySummary.model_validate(policy),
        earliest_start_at=now + policy.min_lead,
        latest_start_at=now + policy.advance_limit,
        permissible_end_times=ends,
    )
