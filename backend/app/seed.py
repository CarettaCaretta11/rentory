"""Demo data: `python -m app.seed`. Safe to run twice (skips if data exists).

Everyone: add your own demo rows (items, reservations...) in a function below and call it
from main(), so the whole team and the Dec 7 demo share one realistic dataset.

All seeded accounts use the password  rentory-dev-pass  (once Dat's login exists).
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.models import User
from app.auth.service import hash_password
from app.core.db import SessionLocal
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from app.orgs.service import create_personal_org

DEV_PASSWORD = "rentory-dev-pass"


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


def main() -> None:
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)) is not None:
            print("Seed skipped: database already has users.")
            return
        seed_core(db)
        # seed_catalog(db)       # Lull
        # seed_reservations(db)  # Lull / Minh
        db.commit()
        print("Seeded demo data. Password for every account:", DEV_PASSWORD)


if __name__ == "__main__":
    main()
