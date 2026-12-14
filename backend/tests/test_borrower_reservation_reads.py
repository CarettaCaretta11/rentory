"""L7 borrower list and detail API contracts."""

from datetime import timedelta

import pytest

from app.loans.state import TransactionStatus
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from app.reservations import borrower
from tests.conftest import login
from tests.test_reservation_models import _reservation
from tests.test_reservation_models import reservation_data as reservation_data

VIEWER_FIELDS = {"number", "provider_name", "item_name", "start_at", "end_at", "quantity", "status"}
EDITOR_SUMMARY_FIELDS = VIEWER_FIELDS | {"id", "can_cancel"}
EDITOR_DETAIL_FIELDS = EDITOR_SUMMARY_FIELDS | {
    "purpose",
    "person_in_charge_id",  # L10
    "person_in_charge_name",
    "can_change_person_in_charge",  # L10
    "approval_deadline",
    "pickup_deadline",
    "counter_at_booking",
    "impact",
}


@pytest.fixture
def scenario(db, reservation_data, monkeypatch):
    data = reservation_data
    now = data["start"] - timedelta(days=1)
    monkeypatch.setattr(borrower, "utcnow", lambda: now)
    membership = Membership(
        organization_id=data["borrower"].id, user_id=data["applicant"].id, role=Role.OWNER
    )
    row = _reservation(
        data,
        created_at=now,
        provider_name_snapshot="Provider at booking",
        item_name_snapshot="Item at booking",
        counter_snapshot={"place_name": "Old counter", "location_guidance": "First floor"},
        creation_receipt={"version": 1, "receipt": {"purpose": "private"}},
    )
    db.add_all([membership, row])
    db.flush()
    return data, membership, row


def _list_path(org_id):
    return f"/api/v1/orgs/{org_id}/reservations"


@pytest.mark.parametrize("detail", [False, True])
def test_authentication_and_active_org_membership(client, db, make_user, scenario, detail):
    data, _, row = scenario
    path = _list_path(data["borrower"].id) + (f"/{row.number}" if detail else "")
    assert client.get(path).status_code == 401
    login(client, make_user())
    assert client.get(path).status_code == 404
    login(client, data["applicant"])
    assert client.get(path).status_code == 200
    data["borrower"].status = OrgStatus.TERMINATED
    db.flush()
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("role", [Role.VIEWER, Role.OWNER, Role.ADMIN, Role.EDITOR])
def test_explicit_role_fields_and_both_references(client, db, scenario, role):
    data, membership, row = scenario
    membership.role = role
    db.flush()
    login(client, data["applicant"])
    path = _list_path(data["borrower"].id)
    response = client.get(path)
    assert response.status_code == 200
    summary = response.json()["items"][0]
    expected_list_fields = VIEWER_FIELDS if role == Role.VIEWER else EDITOR_SUMMARY_FIELDS
    assert set(summary) == expected_list_fields
    responses = [client.get(f"{path}/{ref}") for ref in (row.number, row.id)]
    assert all(response.status_code == 200 for response in responses)
    by_number, by_id = (response.json() for response in responses)
    assert by_number == by_id
    if role == Role.VIEWER:
        assert set(by_number) == VIEWER_FIELDS
        assert by_number == summary
    else:
        assert set(by_number) == EDITOR_DETAIL_FIELDS
        assert by_number["id"] == row.id
        assert by_number["can_cancel"] is True
        assert by_number["purpose"] == row.purpose
        assert by_number["person_in_charge_name"] == data["applicant"].name


def test_scopes_list_and_both_reference_types_to_requested_org(client, db, scenario):
    data, _, primary = scenario
    other = Organization(kind=OrgKind.GROUP, name="Another eligible org", status=OrgStatus.ACTIVE)
    db.add(other)
    db.flush()
    db.add(Membership(organization_id=other.id, user_id=data["applicant"].id, role=Role.EDITOR))
    second = _reservation(data, borrower_org_id=other.id)
    db.add(second)
    db.flush()
    login(client, data["applicant"])
    for org_id, own, outside in (
        (data["borrower"].id, primary, second),
        (other.id, second, primary),
    ):
        path = _list_path(org_id)
        response = client.get(path)
        assert response.status_code == 200
        assert response.json()["total"] == 1
        assert [entry["number"] for entry in response.json()["items"]] == [own.number]
        for ref in (outside.number, outside.id):
            assert client.get(f"{path}/{ref}").status_code == 404


def test_list_is_newest_first_with_fixed_pages_and_id_tiebreaker(client, db, scenario):
    data, _, first = scenario
    older, tied, newest = (
        [_reservation(data, created_at=first.created_at - timedelta(hours=1))],
        [_reservation(data, created_at=first.created_at) for _ in range(20)],
        [_reservation(data, created_at=first.created_at + timedelta(hours=1))],
    )
    db.add_all([*older, *tied, *newest])
    db.flush()
    login(client, data["applicant"])
    path = _list_path(data["borrower"].id)
    expected = [row.number for row in [*newest, *reversed(tied), first, *older]]
    for page, numbers in ((1, expected[:20]), (2, expected[20:]), (3, [])):
        response = client.get(path, params={"page": page})
        assert response.status_code == 200
        result = response.json()
        assert (result["page"], result["page_size"], result["total"]) == (page, 20, 23)
        assert [entry["number"] for entry in result["items"]] == numbers
    assert client.get(path, params={"page": 0}).status_code == 422


def test_reads_booking_snapshots_even_when_catalog_is_hidden(client, db, scenario):
    data, membership, row = scenario
    data["provider"].name = "Renamed provider"
    data["provider"].is_public = False
    data["provider"].status = OrgStatus.TERMINATED
    data["item_type"].name = "Renamed item"
    data["item_type"].is_public = False
    db.flush()
    login(client, data["applicant"])
    path = _list_path(data["borrower"].id)
    assert client.get(f"/api/v1/items/{row.item_type_id}").status_code == 404
    detail = client.get(f"{path}/{row.id}")
    assert detail.status_code == 200
    assert detail.json()["provider_name"] == "Provider at booking"
    assert detail.json()["item_name"] == "Item at booking"
    assert detail.json()["counter_at_booking"] == row.counter_snapshot
    membership.role = Role.VIEWER
    db.flush()
    viewer = client.get(f"{path}/{row.number}")
    assert viewer.status_code == 200
    assert set(viewer.json()) == VIEWER_FIELDS
    assert viewer.json()["item_name"] == "Item at booking"
    assert client.get(path).json()["items"] == [viewer.json()]


def test_missing_reference_and_legacy_empty_counter(client, db, scenario):
    data, _, row = scenario
    row.counter_snapshot = {}
    row.status = TransactionStatus.CONFIRMED
    row.pickup_deadline = row.created_at
    db.flush()
    login(client, data["applicant"])
    path = _list_path(data["borrower"].id)
    result = client.get(f"{path}/{row.number}")
    assert result.status_code == 200
    assert result.json()["counter_at_booking"] is None
    assert result.json()["can_cancel"] is False
    assert result.json()["status"] == "confirmed"
    for reference in ("R-NOT-FOUND", "0", "99999999999999999999"):
        assert client.get(f"{path}/{reference}").status_code == 404
