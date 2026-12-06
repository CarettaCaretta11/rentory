"""Exercise taxonomy and item association writes in independent PostgreSQL sessions."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.catalog import service
from app.catalog.models import Category, ItemType, ItemTypeTag, Tag
from app.catalog.schemas import ItemTypeCreate
from app.orgs.models import Organization, OrgKind


@pytest.fixture
def taxonomy(engine):
    with Session(engine, expire_on_commit=False) as db, db.begin():
        provider = Organization(kind=OrgKind.PROVIDER, name="Taxonomy concurrency")
        db.add(provider)
        db.flush()
        provider_id = provider.id
        source = Category(provider_id=provider_id, name="Source")
        replacement = Category(provider_id=provider_id, name="Replacement")
        tag = Tag(provider_id=provider_id, name="Tag")
        db.add_all([source, replacement, tag])
        db.flush()
        ids = (provider_id, source.id, replacement.id, tag.id)
    yield ids
    with Session(engine) as db, db.begin():
        for model in (ItemType, Category, Tag):
            db.execute(delete(model).where(model.provider_id == provider_id))
        db.execute(delete(Organization).where(Organization.id == provider_id))


@pytest.mark.parametrize(
    "race",
    [
        "create_then_replace",
        "replace_then_edit",
        "replace_then_create",
        "competing_replacements",
        "delete_tag_then_edit",
    ],
)
def test_taxonomy_serializes_association_writes(engine, taxonomy, race):
    provider, source, replacement, tag = taxonomy
    body = ItemTypeCreate(
        name="Tent", description="Tent", category_id=source, tag_ids=[tag], lending_target="both"
    )
    with Session(engine) as db:
        item = service.create_item_type(db, provider_id=provider, body=body)
    pids = Queue()

    def replace(db, origin=source, target=replacement):
        service.delete_category(
            db, provider_id=provider, category_id=origin, replacement_category_id=target
        )

    def edit(db, **changes):
        return service.update_item_type(
            db, provider_id=provider, item_type_id=item.id, changes=changes
        )

    def second():
        with Session(engine) as db:
            pids.put(db.scalar(text("SELECT pg_backend_pid()")))
            try:
                if race == "create_then_replace":
                    replace(db)
                elif race == "replace_then_edit":
                    return edit(db, name="Renamed")
                elif race == "replace_then_create":
                    service.create_item_type(db, provider_id=provider, body=body)
                elif race == "competing_replacements":
                    replace(db, origin=replacement, target=source)
                else:
                    edit(db, tag_ids=[tag])
            except service.CatalogNotFound:
                return "not_found"
        return None

    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as first:
        pid = first.scalar(text("SELECT pg_backend_pid()"))
        service._lock_taxonomy(first, provider)
        future = pool.submit(second)
        waiting_pid = pids.get(timeout=8)
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
            until = monotonic() + 8
            while monotonic() < until:
                blockers = observer.scalar(
                    text("SELECT pg_blocking_pids(:pid)"), {"pid": waiting_pid}
                )
                if pid in blockers:
                    break
                sleep(0.02)
            else:
                first.rollback()
                pytest.fail("Second taxonomy writer did not wait on the provider lock")
        if race == "create_then_replace":
            service.create_item_type(first, provider_id=provider, body=body)
        elif race == "delete_tag_then_edit":
            service.delete_tag(first, provider_id=provider, tag_id=tag)
        else:
            replace(first)
        result = future.result(timeout=10)

    with Session(engine) as db:
        categories = db.scalars(
            select(ItemType.category_id).where(ItemType.provider_id == provider)
        ).all()
        if race == "create_then_replace":
            assert result is None and categories == [replacement, replacement]
        elif race == "replace_then_edit":
            assert result.name == "Renamed" and categories == [replacement]
        elif race in {"competing_replacements", "replace_then_create"}:
            assert result == "not_found" and categories == [replacement]
        else:
            assert result == "not_found" and categories == [source]
            assert db.scalar(select(ItemTypeTag).where(ItemTypeTag.item_type_id == item.id)) is None
