"""Install the bundled catalog photos during demo initialization."""

from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.models import Asset, ItemType, ItemTypePhoto
from app.catalog.photo_service import list_photos
from app.core import storage
from app.orgs.models import Organization

ASSETS = Path(__file__).with_name("demo_assets")
GALLERIES = (
    ("KAIST Clubs Union", "CHAIR-001", (("folding-chair.jpg", 0, True),)),
    (
        "KAIST Clubs Union",
        "SPK-001",
        (
            ("bluetooth-speaker-1.jpg", 0, False),
            ("bluetooth-speaker-2.jpg", 1, True),
        ),
    ),
    (
        "KAIST Clubs Union",
        "TENT-001",
        (
            ("camping-tent-1.jpg", 0, False),
            ("camping-tent-2.jpg", 1, True),
        ),
    ),
    ("KAIST Sports Center", "BALL-001", (("basketball.jpg", 1, True),)),
    ("KAIST Sports Center", "BAD-001", (("badminton-set.jpg", 0, True),)),
)


def seed(db: Session) -> str:
    added = restored = 0
    for provider, asset_number, gallery in GALLERIES:
        item = db.scalar(
            select(ItemType)
            .join(Organization, Organization.id == ItemType.provider_id)
            .join(
                Asset,
                (Asset.provider_id == ItemType.provider_id) & (Asset.item_type_id == ItemType.id),
            )
            .where(Organization.name == provider, Asset.asset_number == asset_number)
            .with_for_update(of=ItemType)
        )
        if item is None:
            continue

        photos = list_photos(db, item.provider_id, item.id)
        existing_refs = {photo.file_ref for photo in photos}
        for filename, position, representative in gallery:
            key = f"rentory/demo/catalog/{provider}/{asset_number}/{filename}"
            ref = uuid5(NAMESPACE_URL, key).hex + Path(filename).suffix
            bundled = ref in existing_refs
            if photos and not bundled:
                continue

            try:
                with storage.open(ref):
                    pass
            except FileNotFoundError:
                with (ASSETS / filename).open("rb") as source:
                    storage.save_upload(source, ref=ref)
                if bundled:
                    restored += 1

            if not photos:
                db.add(
                    ItemTypePhoto(
                        provider_id=item.provider_id,
                        item_type_id=item.id,
                        file_ref=ref,
                        sort_order=position,
                        is_representative=representative,
                    )
                )
                added += 1

    return f"Added {added} demo photos and restored {restored} missing demo files."
