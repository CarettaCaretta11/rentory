"""HTTP contract tests using the real creation service and committed PostgreSQL fixtures."""

from datetime import UTC, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.catalog.models import Asset, AssetOperatingStatus, ItemType, LendingTarget
from app.core.db import get_db
from app.main import app
from app.orgs.models import Membership, Organization, OrgStatus, Role
from app.orgs.schemas import Counter
from app.reservations import creation, options
from app.reservations.models import Reservation, ReservationAsset
from tests.test_reservation_creation import END, NOW, START
from tests.test_reservation_creation import intake as intake

HEADERS = {"Idempotency-Key": "request-1"}


@pytest.fixture
def api_client(engine, intake, monkeypatch):
    def session():
        with Session(engine, expire_on_commit=False, autoflush=False) as db:
            yield db

    monkeypatch.setattr(options, "utcnow", lambda: NOW)
    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    with TestClient(app, headers={"X-Rentory-CSRF": "1"}, raise_server_exceptions=False) as client:
        yield client


def _url(intake, endpoint="reservations", *, org_id=None):
    return f"/api/v1/orgs/{org_id if org_id is not None else intake['org']}/{endpoint}"


def _body(intake, **changes):
    return {
        "item_type_id": intake["items"][0],
        "quantity": 1,
        "start_at": START.isoformat(),
        "end_at": END.isoformat(),
        "purpose": "  Club trip  ",
    } | changes


def _login(client, intake):
    assert client.post(f"/api/v1/dev/login-as/{intake['applicant']}").status_code == 200


@pytest.mark.parametrize("method", ["post", "get"])
def test_authentication_and_borrowing_role(api_client, engine, intake, method):
    def send(org_id=None):
        if method == "post":
            return api_client.post(_url(intake, org_id=org_id), headers=HEADERS, json=_body(intake))
        return api_client.get(
            _url(intake, "reservation-options", org_id=org_id),
            params={"item_type_id": intake["items"][0]},
        )

    assert send().status_code == 401
    _login(api_client, intake)
    assert send(org_id=intake["provider"]).status_code == 404
    with Session(engine) as db, db.begin():
        membership = db.scalar(
            select(Membership).where(Membership.organization_id == intake["org"])
        )
        membership.role = Role.VIEWER
    assert send().status_code == 403


@pytest.mark.parametrize(
    ("changes", "headers", "location"),
    [
        ({}, {}, ["header", "Idempotency-Key"]),
        ({"start_at": "2026-12-02T12:00:00"}, HEADERS, ["body", "start_at"]),
        ({"start_at": "2026-12-02T12:00:00.0000001+09:00"}, HEADERS, ["body", "start_at"]),
        ({"end_at": 1796173200}, HEADERS, ["body", "end_at"]),
        ({"quantity": "1"}, HEADERS, ["body", "quantity"]),
        ({"quantity": True}, HEADERS, ["body", "quantity"]),
        ({"provider_id": 5}, HEADERS, ["body", "provider_id"]),
        ({"item_type_id": 0}, HEADERS, ["body", "item_type_id"]),
    ],
)
def test_malformed_requests_use_standard_validation(api_client, intake, changes, headers, location):
    _login(api_client, intake)
    response = api_client.post(_url(intake), headers=headers, json=_body(intake, **changes))
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == location


def test_commits_and_replays_same_creation_receipt(api_client, engine, intake):
    _login(api_client, intake)
    first = api_client.post(_url(intake), headers=HEADERS, json=_body(intake))
    assert first.status_code == 201, first.text
    receipt = first.json()
    assert set(receipt) == {
        "id",
        "number",
        "borrower_org_id",
        "provider_id",
        "provider_name",
        "item_type_id",
        "item_name",
        "quantity",
        "start_at",
        "end_at",
        "purpose",
        "created_at",
        "initial_status",
        "approval_deadline",
        "pickup_deadline",
        "policy_version",
        "counter",
    }
    assert receipt["initial_status"] == "pending_approval"
    assert receipt["purpose"] == "Club trip"
    assert receipt["counter"] == {"place_name": "Counter", "location_guidance": "First floor"}
    with Session(engine) as db:
        row = db.get(Reservation, receipt["id"])
        assert row.creation_receipt == {"version": 1, "receipt": receipt}
        assert db.get(ReservationAsset, (row.id, intake["assets"][0])) is not None
    match = api_client.post(
        _url(intake),
        headers=HEADERS,
        json=_body(intake, start_at=START.astimezone(UTC).isoformat(), purpose="Club trip"),
    )
    assert (match.status_code, match.json()) == (200, receipt)
    mismatch = api_client.post(
        _url(intake), headers=HEADERS, json=_body(intake, purpose="Different")
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "idempotency_conflict"


@pytest.mark.parametrize(
    ("changes", "headers", "status", "code"),
    [
        ({"quantity": 0}, HEADERS, 422, "invalid_quantity"),
        ({"quantity": 2}, HEADERS, 409, "insufficient_availability"),
        ({"purpose": " "}, HEADERS, 422, "invalid_purpose"),
        ({"end_at": (END + timedelta(minutes=1)).isoformat()}, HEADERS, 422, "invalid_period"),
        ({}, {"Idempotency-Key": "invalid key"}, 422, "invalid_idempotency_key"),
        ({"item_type_id": 2147483647}, HEADERS, 404, None),
    ],
)
def test_service_errors_are_mapped(api_client, intake, changes, headers, status, code):
    _login(api_client, intake)
    response = api_client.post(_url(intake), headers=headers, json=_body(intake, **changes))
    assert response.status_code == status
    detail = response.json()["detail"]
    if code is None:
        assert detail == "Item not found"
    else:
        assert detail["code"] == code
        assert detail["message"]
        if code in {"invalid_purpose", "invalid_quantity"}:
            assert detail["field"] == code.removeprefix("invalid_")


def test_lending_target_mismatch_returns_business_validation(api_client, engine, intake):
    _login(api_client, intake)
    with Session(engine) as db, db.begin():
        db.get(ItemType, intake["items"][0]).lending_target = LendingTarget.INDIVIDUALS_ONLY
    response = api_client.post(_url(intake), headers=HEADERS, json=_body(intake))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "lending_target_mismatch"


def test_assignment_failure_rolls_back_http_request(api_client, engine, intake):
    _login(api_client, intake)
    with engine.begin() as conn:
        conn.execute(
            text(
                f"ALTER TABLE reservation_assets ADD CONSTRAINT l6_api_reject_asset "
                f"CHECK (asset_id <> {intake['assets'][0]})"
            )
        )
    try:
        response = api_client.post(_url(intake), headers=HEADERS, json=_body(intake))
        assert response.status_code == 500
        with Session(engine) as db:
            assert (
                db.scalar(
                    select(Reservation.id).where(Reservation.borrower_org_id == intake["org"])
                )
                is None
            )
            assert (
                db.scalar(
                    select(ReservationAsset.asset_id).where(
                        ReservationAsset.asset_id == intake["assets"][0]
                    )
                )
                is None
            )
    finally:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE reservation_assets DROP CONSTRAINT l6_api_reject_asset"))
    assert api_client.post(_url(intake), headers=HEADERS, json=_body(intake)).status_code == 201


def test_options_summary_and_end_slots_are_policy_only(api_client, engine, intake):
    _login(api_client, intake)
    with Session(engine) as db, db.begin():
        db.get(Asset, intake["assets"][0]).operating_status = AssetOperatingStatus.UNDER_REPAIR
    url = _url(intake, "reservation-options")
    params = {"item_type_id": intake["items"][0]}
    result = api_client.get(url, params=params)
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["provider"] == {"id": intake["provider"], "name": "Provider"}
    assert payload["item"] == {"id": intake["items"][0], "name": "Tent"}
    assert payload["policy"] == intake["policy"].model_dump(
        mode="json",
        exclude={"provider_id", "counter", "extension_minutes", "extension_total_minutes"},
    )
    assert payload["permissible_end_times"] == []
    assert payload["earliest_start_at"] == (NOW + intake["policy"].min_lead).isoformat()
    assert payload["latest_start_at"] == (NOW + intake["policy"].advance_limit).isoformat()
    params |= {
        "start_at": START.astimezone(UTC).isoformat(),
        "return_date": START.date().isoformat(),
    }
    slots = api_client.get(url, params=params)
    assert slots.status_code == 200, slots.text
    assert slots.json()["permissible_end_times"] == [
        (START + timedelta(minutes=30 * n)).isoformat() for n in range(1, 13)
    ]
    intake["policy"] = intake["policy"].model_copy(
        update={"closure_dates": ((START + timedelta(days=1)).date(),)}
    )
    closed = api_client.get(
        url, params=params | {"return_date": (START + timedelta(days=1)).date().isoformat()}
    )
    assert closed.status_code == 200
    assert closed.json()["permissible_end_times"] == []
    denied = api_client.post(_url(intake), headers=HEADERS, json=_body(intake))
    assert (denied.status_code, denied.json()["detail"]["code"]) == (
        409,
        "insufficient_availability",
    )


@pytest.mark.parametrize(
    "params",
    [
        {"start_at": START.isoformat()},
        {"return_date": START.date().isoformat()},
        {
            "start_at": (START + timedelta(minutes=1)).isoformat(),
            "return_date": START.date().isoformat(),
        },
    ],
)
def test_options_reject_missing_pair_and_invalid_pickup(api_client, intake, params):
    _login(api_client, intake)
    response = api_client.get(
        _url(intake, "reservation-options"), params={"item_type_id": intake["items"][0]} | params
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_period"


def test_options_require_iso_calendar_date(api_client, intake):
    _login(api_client, intake)
    response = api_client.get(
        _url(intake, "reservation-options"),
        params={
            "item_type_id": intake["items"][0],
            "start_at": START.isoformat(),
            "return_date": "0",
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "return_date"]


def test_missing_counter_and_hidden_provider(api_client, engine, intake):
    _login(api_client, intake)
    url = _url(intake, "reservation-options")
    params = {"item_type_id": intake["items"][0]}
    intake["policy"] = intake["policy"].model_copy(
        update={"counter": Counter(place_name="Counter", location_guidance=" ")}
    )
    for response in (
        api_client.get(url, params=params),
        api_client.post(_url(intake), headers=HEADERS, json=_body(intake)),
    ):
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "counter_incomplete"
    with Session(engine) as db, db.begin():
        db.get(Organization, intake["provider"]).status = OrgStatus.TERMINATED
    assert api_client.get(url, params=params).status_code == 404


def test_policy_lookup_error_maps_to_not_found(api_client, intake, monkeypatch):
    def missing_policy(_db, _provider_id):
        raise LookupError

    monkeypatch.setattr(creation, "get_lending_policy", missing_policy)
    _login(api_client, intake)
    assert (
        api_client.get(
            _url(intake, "reservation-options"), params={"item_type_id": intake["items"][0]}
        ).status_code
        == 404
    )
    assert api_client.post(_url(intake), headers=HEADERS, json=_body(intake)).status_code == 404


def test_openapi_documents_receipt_options_and_errors():
    spec = app.openapi()
    post = spec["paths"]["/api/v1/orgs/{org_id}/reservations"]["post"]
    get = spec["paths"]["/api/v1/orgs/{org_id}/reservation-options"]["get"]
    schemas = spec["components"]["schemas"]
    assert set(post["responses"]) == {"200", "201", "401", "403", "404", "409", "422"}
    assert set(get["responses"]) == {"200", "401", "403", "404", "409", "422"}
    assert any(
        p["in"] == "header" and p["name"] == "Idempotency-Key" and p["required"]
        for p in post["parameters"]
    )
    for code in ("200", "201"):
        schema = post["responses"][code]["content"]["application/json"]["schema"]
        assert schema["$ref"].endswith("/CreationReceipt")
    assert set(schemas["ReservationCreate"]["required"]) == {
        "item_type_id",
        "quantity",
        "start_at",
        "end_at",
        "purpose",
    }
    assert schemas["ReservationCreate"]["properties"]["start_at"]["format"] == "date-time"
    assert "initial_status" in schemas["CreationReceipt"]["required"]
    assert "asset_ids" not in schemas["CreationReceipt"]["properties"]
    params = {p["name"]: p["required"] for p in get["parameters"] if p["in"] == "query"}
    assert params == {"item_type_id": True, "start_at": False, "return_date": False}
