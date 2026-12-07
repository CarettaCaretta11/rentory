"""Demo data: `python -m app.seed`. Safe to run twice: each part skips if its data exists.

Everyone: add your own demo rows (items, reservations...) in a function below and call it
from main(), so the whole team and the Dec 7 demo share one realistic dataset.

All seeded accounts use the password  rentory-dev-pass, or $SEED_PASSWORD if it is set
(the demo stack sets it, see docs/demo.md).
"""

import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import demo_data
from app.auth.models import User
from app.auth.service import hash_password
from app.catalog.models import Asset, Category, ItemType, LendingTarget
from app.core.db import SessionLocal
from app.orgs.models import (
    Membership,
    Organization,
    OrgKind,
    OrgStatus,
    ProviderCounter,
    Role,
)
from app.orgs.service import create_personal_org

DEV_PASSWORD = os.environ.get("SEED_PASSWORD") or "rentory-dev-pass"


def _user(db: Session, email: str, name: str, student_id: str, *, admin: bool = False) -> User:
    u = User(
        email=email,
        name=name,
        student_id=student_id,
        password_hash=hash_password(DEV_PASSWORD),
        is_platform_admin=admin,
    )
    db.add(u)
    db.flush()
    create_personal_org(db, u)
    return u


def seed_core(db: Session) -> None:
    _user(db, "admin@kaist.ac.kr", "Platform Admin", "20200001", admin=True)
    op1 = _user(db, "clubs.op1@kaist.ac.kr", "Jiwoo Han", "20210002")
    op2 = _user(db, "clubs.op2@kaist.ac.kr", "Minseo Park", "20220003")
    alice = _user(db, "alice@kaist.ac.kr", "Alice Kim", "20230004")
    bob = _user(db, "bob@kaist.ac.kr", "Bob Lee", "20240005")

    clubs = Organization(
        kind=OrgKind.PROVIDER,
        name="KAIST Clubs Union",
        description="Lends tents, chairs, speakers and more to KAIST clubs.",
        status=OrgStatus.ACTIVE,
        is_public=True,
    )
    climbing = Organization(
        kind=OrgKind.GROUP,
        name="KAIST Climbing Club",
        description="Weekend climbing trips.",
        status=OrgStatus.ACTIVE,
    )
    db.add_all([clubs, climbing])
    db.flush()
    db.add_all(
        [
            # Two operators so the self-transaction rule (BR-03) can always be satisfied
            Membership(user_id=op1.id, organization_id=clubs.id, role=Role.PROVIDER_ADMIN),
            Membership(user_id=op2.id, organization_id=clubs.id, role=Role.PROVIDER_OPERATOR),
            Membership(user_id=alice.id, organization_id=climbing.id, role=Role.OWNER),
            Membership(user_id=bob.id, organization_id=climbing.id, role=Role.VIEWER),
        ]
    )


# Clubs Union catalog: (category, name, prefix, how many units, description, precautions)
DEMO_CATALOG = [
    ("Furniture", "Folding chair", "CHAIR", 8, "Steel folding chair, seats one adult.", None),
    (
        "Furniture",
        "Folding table",
        "TABLE",
        3,
        "180 x 75 cm table, seats six.",
        "Carry with two people.",
    ),
    (
        "Outdoor",
        "Camping tent",
        "TENT",
        4,
        "4-person dome tent with rain fly and pegs.",
        "Dry it completely before returning.",
    ),
    (
        "Audio",
        "Bluetooth speaker",
        "SPK",
        2,
        "Portable speaker, about 8 h battery.",
        "Return it charged.",
    ),
]


def seed_catalog(db: Session) -> None:
    """Public item types with Normal assets so reservations can be tried right away."""
    clubs = db.scalar(select(Organization).where(Organization.name == "KAIST Clubs Union"))
    if clubs is None:
        return
    categories: dict[str, Category] = {}
    for cat_name, name, prefix, count, description, precautions in DEMO_CATALOG:
        if cat_name not in categories:
            categories[cat_name] = Category(provider_id=clubs.id, name=cat_name)
            db.add(categories[cat_name])
            db.flush()
        item = ItemType(
            provider_id=clubs.id,
            category_id=categories[cat_name].id,
            name=name,
            description=description,
            precautions=precautions,
            lending_target=LendingTarget.BOTH,
            is_public=True,
        )
        db.add(item)
        db.flush()
        db.add_all(
            Asset(provider_id=clubs.id, item_type_id=item.id, asset_number=f"{prefix}-{i:03d}")
            for i in range(1, count + 1)
        )


def seed_counter(db: Session) -> str:
    """Without a counter the Clubs Union can't take reservations (BR-RES-02)."""
    clubs = db.scalar(select(Organization).where(Organization.name == "KAIST Clubs Union"))
    if clubs is None:
        return "No Clubs Union: counter skipped."
    if db.get(ProviderCounter, clubs.id) is not None:
        return "Counter already set: skipped."
    db.add(
        ProviderCounter(
            provider_id=clubs.id,
            place_name="Clubs Union office",
            location_guidance="Student Center 2F",
        )
    )
    return "Seeded the Clubs Union counter."


def main() -> None:
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)) is None:
            seed_core(db)
            db.flush()
            print("Seeded users and organizations.")
        else:
            print("Users already exist: skipped.")

        if db.scalar(select(ItemType.id).limit(1)) is None:
            seed_catalog(db)
            print("Seeded the Clubs Union catalog (4 item types, 17 units).")
        else:
            print("Catalog already exists: skipped.")

        print(seed_counter(db))
        db.flush()

        # More roles, a second provider and club, and reservations in every stage (client
        # feedback, 6 Dec). Both are idempotent; see app/demo_data.py.
        # They must never stop the app from starting (Render runs this on every start), so a
        # failure only skips them.
        for label, part in (
            ("Demo extras", demo_data.seed_extras),
            ("Demo reservations", demo_data.seed_scenarios),
        ):
            try:
                with db.begin_nested():
                    print(part(db))
            except Exception as exc:  # noqa: BLE001
                print(f"{label} skipped: {exc!r}")
        db.commit()


if __name__ == "__main__":
    main()
