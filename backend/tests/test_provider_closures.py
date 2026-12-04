"""S4: closure days and provider visibility (RES-POLICY-04, BR-RES-02, BR-ORG-01)."""

from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import select

from app.core.time import KST, to_kst, utcnow
from app.loans.state import TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, ProviderCounter, Role
from app.orgs.service import get_lending_policy
from app.reservations.policy import _operating_hours
from tests.conftest import login
from tests.test_loans_review import _join, build

COUNTER = {"place_name": "Clubs Union office", "location_guidance": "Student Center 2F"}


def today():
    return to_kst(utcnow()).date()


@pytest.fixture
def provider(db) -> Organization:
    org = Organization(kind=OrgKind.PROVIDER, name="Clubs Union")
    db.add(org)
    db.flush()
    return org


def _staff(db, make_user, provider, role):
    user = make_user()
    db.add(Membership(user_id=user.id, organization_id=provider.id, role=role))
    db.flush()
    return user


def days_url(provider, day=None):
    base = f"/api/v1/providers/{provider.id}/closure-days"
    return f"{base}/{day.isoformat()}" if day else base


def vis_url(provider):
    return f"/api/v1/providers/{provider.id}/visibility"


# --- closure days -------------------------------------------------------------------------


def test_admin_adds_and_removes_closure_days(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    d1, d2 = today() + timedelta(days=10), today() + timedelta(days=3)

    for d in (d1, d2):
        r = client.post(days_url(provider), json={"day": d.isoformat()})
        assert r.status_code == 201, r.text
        assert r.json() == {"day": d.isoformat(), "affected_reservations": []}
    assert client.get(days_url(provider)).json() == [d2.isoformat(), d1.isoformat()]

    # Reservation rules see the current closure days (BR-RES-02)
    policy = get_lending_policy(db, provider.id)
    assert policy.closure_dates == (d2, d1)
    assert _operating_hours(policy, d1) is None

    assert client.delete(days_url(provider, d1)).status_code == 204
    assert client.get(days_url(provider)).json() == [d2.isoformat()]
    assert get_lending_policy(db, provider.id).closure_dates == (d2,)


def test_today_can_be_closed(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    assert client.post(days_url(provider), json={"day": today().isoformat()}).status_code == 201


@pytest.mark.parametrize("offset", [-1, 366])
def test_past_and_far_future_days_are_rejected(client, db, make_user, provider, offset):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    day = today() + timedelta(days=offset)
    r = client.post(days_url(provider), json={"day": day.isoformat()})
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"][-1] == "day"
    assert get_lending_policy(db, provider.id).closure_dates == ()


def test_duplicate_add_and_unknown_remove(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    day = today() + timedelta(days=5)
    assert client.post(days_url(provider), json={"day": day.isoformat()}).status_code == 201
    assert client.post(days_url(provider), json={"day": day.isoformat()}).status_code == 409
    other = day + timedelta(days=1)
    assert client.delete(days_url(provider, other)).status_code == 404


def test_operator_reads_but_cannot_change(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_OPERATOR))
    day = (today() + timedelta(days=5)).isoformat()
    assert client.get(days_url(provider)).status_code == 200
    assert client.post(days_url(provider), json={"day": day}).status_code == 403
    assert client.delete(f"{days_url(provider)}/{day}").status_code == 403


def test_outsiders_get_404(client, db, make_user, provider):
    login(client, make_user())
    day = (today() + timedelta(days=5)).isoformat()
    assert client.get(days_url(provider)).status_code == 404
    assert client.post(days_url(provider), json={"day": day}).status_code == 404


def _admin_of(db, make_user, s):
    admin = make_user()
    _join(db, admin, s["provider"], Role.PROVIDER_ADMIN)
    return admin


def test_closing_a_pickup_day_flags_and_notifies_reservations(client, db, make_user):
    s = build(db, make_user)  # pending reservation, pickup in 2 days
    r = s["r"]
    day = to_kst(r.start_at).date()
    login(client, _admin_of(db, make_user, s))

    res = client.post(days_url(s["provider"]), json={"day": day.isoformat()})
    assert res.status_code == 201, res.text
    assert res.json()["affected_reservations"] == [r.number]
    [n] = db.scalars(
        select(Notification).where(Notification.event_type == "reservation.closure_day")
    ).all()
    assert n.user_id == r.person_in_charge_id
    assert r.number in n.title
    assert n.link == f"/reservations/{r.id}"


def test_reservations_on_other_days_are_not_flagged(client, db, make_user):
    s = build(db, make_user)
    r = s["r"]
    # keep the reservation inside one KST day so "the day after" is clearly unrelated
    r.start_at = datetime.combine(to_kst(r.start_at).date(), time(13), KST)
    r.end_at = r.start_at + timedelta(hours=3)
    db.flush()
    login(client, _admin_of(db, make_user, s))
    day = to_kst(r.start_at).date() + timedelta(days=1)
    res = client.post(days_url(s["provider"]), json={"day": day.isoformat()})
    assert res.json()["affected_reservations"] == []


@pytest.mark.parametrize(
    ("status", "blocked"),
    [
        (TransactionStatus.ON_LOAN, True),
        (TransactionStatus.PARTIALLY_RETURNED, True),
        (TransactionStatus.RETURNED, False),
    ],
)
def test_return_day_of_an_on_loan_item_cannot_be_closed(client, db, make_user, status, blocked):
    s = build(db, make_user)
    r = s["r"]
    r.status = status
    db.flush()
    login(client, _admin_of(db, make_user, s))
    day = to_kst(r.end_at).date()

    res = client.post(days_url(s["provider"]), json={"day": day.isoformat()})
    if blocked:
        assert res.status_code == 409
        assert r.number in res.json()["detail"]
        assert get_lending_policy(db, s["provider"].id).closure_dates == ()
    else:
        assert res.status_code == 201
        assert res.json()["affected_reservations"] == []


# --- visibility ---------------------------------------------------------------------------


def test_publish_needs_a_counter_and_unpublish_always_works(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_ADMIN))
    r = client.get(vis_url(provider))
    assert r.json()["is_public"] is False
    assert len(r.json()["publish_blockers"]) == 1  # no counter yet

    r = client.put(vis_url(provider), json={"is_public": True})
    assert r.status_code == 409
    assert "counter" in r.json()["detail"]
    db.refresh(provider)
    assert provider.is_public is False

    assert client.put(f"/api/v1/providers/{provider.id}/counter", json=COUNTER).status_code == 200
    r = client.put(vis_url(provider), json={"is_public": True})
    assert r.status_code == 200
    assert r.json() == {"is_public": True, "publish_blockers": []}
    db.refresh(provider)
    assert provider.is_public is True

    r = client.put(vis_url(provider), json={"is_public": False})
    assert r.json()["is_public"] is False
    db.refresh(provider)
    assert provider.is_public is False


def test_inactive_provider_cannot_be_published(client, db, make_user, provider):
    admin = _staff(db, make_user, provider, Role.PROVIDER_ADMIN)
    db.add(ProviderCounter(provider_id=provider.id, **COUNTER))
    provider.status = OrgStatus.TERMINATED
    db.flush()
    login(client, admin)
    r = client.put(vis_url(provider), json={"is_public": True})
    assert r.status_code in (404, 409)  # a terminated provider may be hidden from its staff
    db.refresh(provider)
    assert provider.is_public is False


def _listed(client):
    return [p["id"] for p in client.get("/api/v1/providers").json()["items"]]


def test_unpublished_provider_disappears_from_browsing(client, db, make_user):
    s = build(db, make_user)
    provider = s["provider"]
    db.add(ProviderCounter(provider_id=provider.id, **COUNTER))
    provider.is_public = True
    db.flush()
    login(client, s["applicant"])
    listed = _listed(client)
    assert provider.id in listed

    login(client, _admin_of(db, make_user, s))
    assert client.put(vis_url(provider), json={"is_public": False}).status_code == 200
    login(client, s["applicant"])
    assert provider.id not in _listed(client)


def test_operator_cannot_change_visibility(client, db, make_user, provider):
    login(client, _staff(db, make_user, provider, Role.PROVIDER_OPERATOR))
    assert client.get(vis_url(provider)).status_code == 200
    assert client.put(vis_url(provider), json={"is_public": False}).status_code == 403
