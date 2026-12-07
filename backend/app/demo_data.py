"""Extra demo data for testers (client feedback, 6 Dec): more roles, a second provider and club,
and reservations in every stage. Called by app.seed on every start; each part is idempotent.

- seed_extras(): Carol (Editor of the Climbing Club), Dave (Owner of the KAIST Film Society) and
  the KAIST Sports Center (Provider Admin sports.op1, Operator sports.op2) with a counter, a
  tagged catalog and items for every lending target, plus tags on two Clubs Union items. Added
  once; anything that already exists by name or email is left alone.
- seed_scenarios(): reservations whose purpose starts with "[Demo]", one per stage, so testers can
  try approval, handover, extensions, return requests, collection and inspection right away.
  A new set is added whenever none of the previous [Demo] reservations is still open, so a tester
  who finishes them all gets a fresh set after the next restart.

The scenarios are written directly, not through the request flow, because most of them start in
the past. They use the provider's current policy and counter, free units only, and the same
history events the real flow writes. One deliberate difference: the "ready for pickup" one keeps
its pickup window open until an hour before its return time instead of 1 hour after the start
(BR-RES-05), so testers can try a handover on any open day that week.
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth.models import User
from app.catalog.models import Asset, Category, ItemType, ItemTypeTag, LendingTarget, Tag
from app.core.time import KST, UTC, to_kst, utcnow
from app.loans.models import LoanEventKind
from app.loans.service import record_event
from app.loans.state import AssetProgress, TransactionStatus
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, ProviderCounter, Role
from app.reservations.creation import CreationReceipt, current_policy_and_counter
from app.reservations.models import InspectionResult, Reservation, ReservationAsset
from app.reservations.service import assignment_interval, eligible_asset_ids_by_item_type

DEMO = "[Demo]"
OPEN = (
    TransactionStatus.PENDING_APPROVAL,
    TransactionStatus.CONFIRMED,
    TransactionStatus.ON_LOAN,
    TransactionStatus.PARTIALLY_RETURNED,
    TransactionStatus.AWAITING_INSPECTION,
)

# Sports Center catalog: (category, name, prefix, units, lending target, tags)
SPORTS_CATALOG = [
    ("Balls", "Basketball", "BALL", 6, LendingTarget.BOTH, ["Ball sports", "Indoor"]),
    ("Rackets", "Badminton set", "BAD", 4, LendingTarget.INDIVIDUALS_ONLY, ["Indoor"]),
    ("Team gear", "Team bibs (set of 10)", "BIB", 3, LendingTarget.ORGANIZATIONS_ONLY, []),
]


# --- helpers ---------------------------------------------------------------------------------


def _user(db: Session, email: str, name: str, student_id: str) -> User:
    from app.seed import _user as make  # the seed's helper also creates the personal org

    existing = db.scalar(select(User).where(User.email == email))
    return existing or make(db, email, name, student_id)


def _org(db: Session, name: str, kind: OrgKind, description: str, public=False) -> Organization:
    org = db.scalar(select(Organization).where(Organization.name == name))
    if org is None:
        org = Organization(
            kind=kind, name=name, description=description, status=OrgStatus.ACTIVE, is_public=public
        )
        db.add(org)
        db.flush()
    return org


def _join(db: Session, user: User, org: Organization, role: Role) -> None:
    exists = db.scalar(
        select(Membership.id).where(
            Membership.user_id == user.id, Membership.organization_id == org.id
        )
    )
    if exists is None:
        db.add(Membership(user_id=user.id, organization_id=org.id, role=role))
        db.flush()


def _tag(db: Session, provider_id: int, name: str) -> Tag:
    tag = db.scalar(select(Tag).where(Tag.provider_id == provider_id, Tag.name == name))
    if tag is None:
        tag = Tag(provider_id=provider_id, name=name)
        db.add(tag)
        db.flush()
    return tag


def _tag_item(db: Session, item: ItemType, tag: Tag) -> None:
    if db.get(ItemTypeTag, (item.provider_id, item.id, tag.id)) is None:
        db.add(ItemTypeTag(provider_id=item.provider_id, item_type_id=item.id, tag_id=tag.id))
        db.flush()


# --- people, a second provider and club --------------------------------------------------------


def seed_extras(db: Session) -> str:
    climbing = db.scalar(select(Organization).where(Organization.name == "KAIST Climbing Club"))
    clubs = db.scalar(select(Organization).where(Organization.name == "KAIST Clubs Union"))
    if climbing is None or clubs is None:
        return "Core demo data missing: extras skipped."

    carol = _user(db, "carol@kaist.ac.kr", "Carol Choi", "20230006")
    _join(db, carol, climbing, Role.EDITOR)
    dave = _user(db, "dave@kaist.ac.kr", "Dave Jung", "20220007")
    film = _org(db, "KAIST Film Society", OrgKind.GROUP, "Screenings and short-film shoots.")
    _join(db, dave, film, Role.OWNER)

    s_admin = _user(db, "sports.op1@kaist.ac.kr", "Hyunwoo Lee", "20190008")
    s_op = _user(db, "sports.op2@kaist.ac.kr", "Seoyeon Kang", "20210009")
    sports = _org(
        db,
        "KAIST Sports Center",
        OrgKind.PROVIDER,
        "Balls, rackets and team gear for students and clubs.",
        public=True,
    )
    _join(db, s_admin, sports, Role.PROVIDER_ADMIN)
    _join(db, s_op, sports, Role.PROVIDER_OPERATOR)
    if db.get(ProviderCounter, sports.id) is None:
        db.add(
            ProviderCounter(
                provider_id=sports.id,
                place_name="Sports Center front desk",
                location_guidance="Sports Complex (N3) 1F, next to the main entrance",
            )
        )
        db.flush()

    categories: dict[str, Category] = {}
    for cat_name, name, prefix, count, target, tags in SPORTS_CATALOG:
        if db.scalar(
            select(ItemType.id).where(ItemType.provider_id == sports.id, ItemType.name == name)
        ):
            continue
        if cat_name not in categories:
            categories[cat_name] = db.scalar(
                select(Category).where(Category.provider_id == sports.id, Category.name == cat_name)
            ) or Category(provider_id=sports.id, name=cat_name)
            db.add(categories[cat_name])
            db.flush()
        item = ItemType(
            provider_id=sports.id,
            category_id=categories[cat_name].id,
            name=name,
            description=f"{name} from the Sports Center.",
            lending_target=target,
            is_public=True,
        )
        db.add(item)
        db.flush()
        db.add_all(
            Asset(provider_id=sports.id, item_type_id=item.id, asset_number=f"{prefix}-{i:03d}")
            for i in range(1, count + 1)
        )
        for tag in tags:
            _tag_item(db, item, _tag(db, sports.id, tag))

    # Tags on the Clubs Union catalog too, so the tag filter has something to find
    for item_name, tag_name in (("Camping tent", "Outdoor"), ("Bluetooth speaker", "Events")):
        item = db.scalar(
            select(ItemType).where(ItemType.provider_id == clubs.id, ItemType.name == item_name)
        )
        if item is not None:
            _tag_item(db, item, _tag(db, clubs.id, tag_name))
    db.flush()
    return "Demo extras ready (Carol, Dave, Film Society, Sports Center)."


# --- reservations in every stage ---------------------------------------------------------------


def _weekday_on_or_after(d: date, policy) -> date:
    while d.weekday() not in policy.operating_weekdays:
        d += timedelta(days=1)
    return d


def _at(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=KST).astimezone(UTC)


def _reservation(
    db: Session,
    *,
    provider: Organization,
    borrower: Organization,
    applicant: User,
    operator: User,
    item_name: str,
    quantity: int,
    start: datetime,
    end: datetime,
    status: TransactionStatus,
    label: str,
    now: datetime,
) -> tuple[Reservation, list[ReservationAsset]] | None:
    item = db.scalar(
        select(ItemType).where(ItemType.provider_id == provider.id, ItemType.name == item_name)
    )
    if item is None:
        return None
    free = eligible_asset_ids_by_item_type(
        db, item_type_ids=[item.id], start=start, end=end, at=now
    )[item.id]
    if len(free) < quantity:
        return None
    policy, counter = current_policy_and_counter(db, provider.id)
    rid = db.execute(
        text("SELECT nextval(pg_get_serial_sequence('reservations', 'id'))")
    ).scalar_one()
    created = min(now, start) - timedelta(hours=2)
    approval_deadline = min(created + timedelta(hours=24), start)
    # Pending ones keep the real deadline; the others keep the window open until 1 h before
    # the return time (see the module docstring).
    pickup_deadline = (
        min(start + timedelta(hours=1), end)
        if status == TransactionStatus.PENDING_APPROVAL
        else end - timedelta(hours=1)
    )
    purpose = f"{DEMO} {label}"
    receipt = CreationReceipt(
        id=rid,
        number=f"R-{rid:08d}",
        borrower_org_id=borrower.id,
        provider_id=provider.id,
        provider_name=provider.name,
        item_type_id=item.id,
        item_name=item.name,
        quantity=quantity,
        start_at=start,
        end_at=end,
        purpose=purpose,
        created_at=created,
        initial_status="pending_approval",
        approval_deadline=approval_deadline,
        pickup_deadline=pickup_deadline,
        policy_version=policy.version,
        counter=counter,
    )
    r = Reservation(
        id=rid,
        number=receipt.number,
        borrower_org_id=borrower.id,
        applicant_id=applicant.id,
        person_in_charge_id=applicant.id,
        provider_id=provider.id,
        provider_name_snapshot=provider.name,
        item_type_id=item.id,
        item_name_snapshot=item.name,
        quantity=quantity,
        start_at=start,
        end_at=end,
        purpose=purpose,
        created_at=created,
        status=status,
        approval_deadline=approval_deadline,
        pickup_deadline=pickup_deadline,
        policy_version=policy.version,
        policy_snapshot=policy.model_dump(mode="json"),
        counter_snapshot=counter.model_dump(mode="json"),
        idempotency_key=f"demo-{rid}",
        creation_receipt={"version": 1, "receipt": receipt.model_dump(mode="json")},
    )
    db.add(r)
    db.flush()
    blocked_from, blocked_until = assignment_interval(start, end)
    units = [
        ReservationAsset(
            reservation_id=rid,
            asset_id=asset_id,
            blocked_from=blocked_from,
            blocked_until=blocked_until,
        )
        for asset_id in sorted(free)[:quantity]
    ]
    db.add_all(units)
    if status != TransactionStatus.PENDING_APPROVAL:
        record_event(db, rid, LoanEventKind.APPROVED, operator.id, "Approved (demo data)")
    if status in (TransactionStatus.ON_LOAN, TransactionStatus.PARTIALLY_RETURNED):
        r.picked_up_at = start + timedelta(minutes=10)
        r.recipient_id = applicant.id
        for ra in units:
            ra.asset_state = AssetProgress.ON_LOAN
        record_event(db, rid, LoanEventKind.PICKED_UP, operator.id, "Handed over (demo data)")
    db.flush()
    return r, units


def seed_scenarios(db: Session) -> str:
    still_open = db.scalar(
        select(Reservation.id)
        .where(Reservation.purpose.startswith(DEMO), Reservation.status.in_(OPEN))
        .limit(1)
    )
    if still_open is not None:
        return "Demo reservations still open: none added."

    def get(model, **by):
        return db.scalar(select(model).filter_by(**by))

    clubs = get(Organization, name="KAIST Clubs Union")
    sports = get(Organization, name="KAIST Sports Center")
    climbing = get(Organization, name="KAIST Climbing Club")
    film = get(Organization, name="KAIST Film Society")
    alice, dave, op1, s_op = (
        get(User, email=e)
        for e in (
            "alice@kaist.ac.kr",
            "dave@kaist.ac.kr",
            "clubs.op1@kaist.ac.kr",
            "sports.op2@kaist.ac.kr",
        )
    )
    if None in (clubs, sports, climbing, film, alice, dave, op1, s_op):
        return "Demo extras missing: no demo reservations added."
    alice_personal = db.scalar(
        select(Organization)
        .join(Membership, Membership.organization_id == Organization.id)
        .where(Membership.user_id == alice.id, Organization.kind == OrgKind.PERSONAL)
    )

    now = utcnow()
    today = to_kst(now).date()
    policy, _ = current_policy_and_counter(db, clubs.id)
    open_t, close_t = policy.opening_time, policy.closing_time
    day = lambda offset: _weekday_on_or_after(today + timedelta(days=offset), policy)  # noqa: E731
    half_hour = to_kst(now).replace(
        minute=0 if to_kst(now).minute < 30 else 30, second=0, microsecond=0
    )

    made = []

    def add(**kw):
        got = _reservation(db, now=now, **kw)
        if got is not None:
            made.append(f"{got[0].number} {kw['label']}")
        return got

    # 1. Waiting for the operator's approval (Clubs Union and Sports Center)
    future = day(2)
    add(
        provider=clubs,
        borrower=climbing,
        applicant=alice,
        operator=op1,
        item_name="Folding table",
        quantity=1,
        start=_at(future, open_t),
        end=_at(future, close_t),
        status=TransactionStatus.PENDING_APPROVAL,
        label="Pending approval: approve or reject it as an operator",
    )
    add(
        provider=sports,
        borrower=film,
        applicant=dave,
        operator=s_op,
        item_name="Basketball",
        quantity=2,
        start=_at(future, open_t),
        end=_at(future, close_t),
        status=TransactionStatus.PENDING_APPROVAL,
        label="Pending approval at the Sports Center",
    )

    # 2. Confirmed and ready for pickup now (window open on any counter day this week)
    add(
        provider=clubs,
        borrower=climbing,
        applicant=alice,
        operator=op1,
        item_name="Folding chair",
        quantity=3,
        start=half_hour.astimezone(UTC) - timedelta(hours=1),
        end=_at(day(5), close_t),
        status=TransactionStatus.CONFIRMED,
        label="Ready for pickup: hand it over at the counter",
    )

    # 3. On loan: try a return request with photos, an extension, collection and inspection
    add(
        provider=clubs,
        borrower=film,
        applicant=dave,
        operator=op1,
        item_name="Camping tent",
        quantity=2,
        start=now - timedelta(days=1),
        end=_at(day(4), close_t),
        status=TransactionStatus.ON_LOAN,
        label="On loan: request a return or an extension",
    )

    # 4. Partly returned: one speaker back and inspected, one still out
    got = add(
        provider=clubs,
        borrower=alice_personal,
        applicant=alice,
        operator=op1,
        item_name="Bluetooth speaker",
        quantity=2,
        start=now - timedelta(days=2),
        end=_at(day(3), close_t),
        status=TransactionStatus.PARTIALLY_RETURNED,
        label="Partly returned: collect and inspect the second unit",
    )
    if got is not None:
        r, units = got
        first = units[0]
        first.asset_state = AssetProgress.INSPECTED_NORMAL
        first.collected_at = now - timedelta(hours=20)
        first.collected_by_id = first.inspected_by_id = op1.id
        first.returned_by_id = alice.id
        first.inspected_at = now - timedelta(hours=19)
        first.inspection_result = InspectionResult.NORMAL
        record_event(db, r.id, LoanEventKind.COLLECTED, op1.id, "First unit back (demo data)")
        record_event(db, r.id, LoanEventKind.INSPECTED, op1.id, "Normal (demo data)")

    # 5. Overdue: on loan past its return time
    add(
        provider=clubs,
        borrower=film,
        applicant=dave,
        operator=op1,
        item_name="Folding table",
        quantity=1,
        start=now - timedelta(days=3),
        end=now - timedelta(days=1),
        status=TransactionStatus.ON_LOAN,
        label="Overdue: on loan past its return time",
    )
    db.flush()
    return (
        f"Added {len(made)} demo reservations: " + "; ".join(made)
        if made
        else "No demo reservations added."
    )
