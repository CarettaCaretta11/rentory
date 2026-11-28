"""Tests for the caller-owned asset status change transaction."""

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm.exc import StaleDataError

from app.catalog.models import Asset, AssetOperatingStatus, AssetStatusHistory
from app.catalog.service import set_asset_status
from tests.test_catalog_models import _asset, _category, _item_type, _provider


@pytest.fixture
def asset(db):
    provider = _provider(db, "Inventory provider")
    return _asset(db, provider, _item_type(db, provider, _category(db, provider)))


def _history(db, asset_id):
    return db.scalars(
        select(AssetStatusHistory)
        .where(AssetStatusHistory.asset_id == asset_id)
        .order_by(AssetStatusHistory.id)
    ).all()


@pytest.mark.parametrize("before", list(AssetOperatingStatus))
@pytest.mark.parametrize("after", list(AssetOperatingStatus))
def test_asset_status_transitions(db, asset, make_user, before, after):
    actor = make_user()
    asset.operating_status = before
    db.flush()
    version = asset.version

    assert set_asset_status(db, asset, after, "  x  ", actor) is asset
    db.flush()

    history = _history(db, asset.id)
    assert asset.operating_status == after
    if before == after:
        assert asset.version == version
        assert history == []
    else:
        assert asset.version == version + 1
        (entry,) = history
        assert entry.before_status == before
        assert entry.after_status == after
        assert entry.actor_id == actor.id
        assert entry.reason == "x"
        assert entry.changed_at is not None


@pytest.mark.parametrize("reason", ["", " \t\n ", "x" * 1001])
def test_invalid_status_reason_changes_nothing(db, asset, make_user, reason):
    actor = make_user()

    with pytest.raises(ValueError, match="1 to 1000"):
        set_asset_status(db, asset, AssetOperatingStatus.LOST, reason, actor)

    assert asset.operating_status == AssetOperatingStatus.NORMAL
    assert asset.version == 1
    assert _history(db, asset.id) == []


def test_caller_can_roll_back_status_and_history_together(db, asset, make_user):
    actor = make_user()
    reason = "x" * 1000
    transaction = db.begin_nested()

    set_asset_status(db, asset, AssetOperatingStatus.UNDER_REPAIR, reason, actor)
    (entry,) = _history(db, asset.id)
    assert entry.reason == reason
    transaction.rollback()

    assert asset.operating_status == AssetOperatingStatus.NORMAL
    assert asset.version == 1
    assert _history(db, asset.id) == []


def test_stale_status_write_does_not_leave_an_audit_row(db, asset, make_user):
    actor = make_user()
    asset_id = asset.id
    version = asset.version
    # Update the database version without synchronizing the already-loaded ORM instance.
    db.execute(
        update(Asset)
        .where(Asset.id == asset_id)
        .values(version=version + 1)
        .execution_options(synchronize_session=False)
    )

    with pytest.raises(StaleDataError), db.begin_nested():
        set_asset_status(db, asset, AssetOperatingStatus.LOST, "Reported missing", actor)
        db.flush()

    db.refresh(asset)
    assert asset.operating_status == AssetOperatingStatus.NORMAL
    assert asset.version == version + 1
    assert _history(db, asset_id) == []
