"""S6: optional per-provider two-factor requirement for staff (BR-ORG-02, SEC-POLICY-08).

Off by default (client QA #1). When a Provider Admin switches it on, staff without two-factor
authentication get 403 from every provider route until they set it up."""

import pytest
from sqlalchemy import select

import tests.test_totp
from app.auth import totp
from app.auth.models import TotpAuthenticator
from app.core.time import utcnow
from app.notifications.models import Notification
from app.orgs.models import Organization, OrgKind, Role
from tests.conftest import login
from tests.test_loans_review import _join
from tests.test_totp import enable, fresh_code

PASSWORD = "test-password-123"  # what make_user() sets
ACTION = "provider.require_totp"


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch):
    """One fixed time for the app's TOTP check and the codes the tests compute."""
    now = utcnow()
    monkeypatch.setattr(totp, "utcnow", lambda: now)
    monkeypatch.setattr(tests.test_totp, "utcnow", lambda: now)


@pytest.fixture
def provider(db) -> Organization:
    org = Organization(kind=OrgKind.PROVIDER, name="Clubs Union")
    db.add(org)
    db.flush()
    return org


@pytest.fixture
def admin(client, db, make_user, provider):
    user = make_user(name="Ada Admin")
    _join(db, user, provider, Role.PROVIDER_ADMIN)
    login(client, user)
    return user


@pytest.fixture
def operator(db, make_user, provider):
    user = make_user(name="Olga Operator")
    _join(db, user, provider, Role.PROVIDER_OPERATOR)
    return user


def with_two_factor(db, user) -> None:
    """Give `user` an active authenticator without the setup dance (only is_enabled matters)."""
    now = utcnow()
    db.add(
        TotpAuthenticator(
            user_id=user.id, secret_enc="x", created_at=now, setup_expires_at=now, activated_at=now
        )
    )
    db.flush()


def url(provider) -> str:
    return f"/api/v1/providers/{provider.id}/two-factor"


def staff_route(provider) -> str:  # any route behind require_provider_role()
    return f"/api/v1/providers/{provider.id}/closure-days"


def reauth(client, db, provider, secret=None):
    """Re-authenticate for the switch; an account with two-factor also sends its code (D4)."""
    body = {"password": PASSWORD, "action": ACTION, "target": str(provider.id)}
    if secret is not None:
        body["totp_code"] = fresh_code(db, secret)
    r = client.post("/api/v1/auth/reauth", json=body)
    assert r.status_code == 204, r.text


def switch(client, db, provider, require, secret=None):
    reauth(client, db, provider, secret)
    return client.put(url(provider), json={"require": require})


def test_off_by_default_and_staff_work_without_two_factor(client, db, provider, admin, operator):
    assert client.get(url(provider)).json() == {
        "require": False,  # the list says who would be blocked if it were switched on
        "staff_without_two_factor": ["Ada Admin", "Olga Operator"],
    }
    login(client, operator)
    assert client.get(staff_route(provider)).status_code == 200


def test_changing_it_needs_reauth(client, db, provider, admin):
    enable(client, admin)
    r = client.put(url(provider), json={"require": True})
    assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")
    assert client.get(url(provider)).json()["require"] is False


def test_admin_needs_their_own_two_factor_first(client, db, provider, admin):
    r = switch(client, db, provider, True)
    assert r.status_code == 409 and "your own account" in r.json()["detail"]
    assert client.get(url(provider)).json()["require"] is False


def test_staff_without_two_factor_are_locked_out_until_they_set_it_up(
    client, db, provider, admin, operator
):
    secret, _ = enable(client, admin)
    r = switch(client, db, provider, True, secret)
    assert r.status_code == 200, r.text
    assert r.json() == {"require": True, "staff_without_two_factor": ["Olga Operator"]}

    assert client.get(staff_route(provider)).status_code == 200  # the admin has it
    login(client, operator)
    r = client.get(staff_route(provider))
    assert r.status_code == 403 and "two-factor" in r.json()["detail"]

    with_two_factor(db, operator)  # after setting it up in the profile
    assert client.get(staff_route(provider)).status_code == 200


def test_blocked_staff_are_told_and_the_admin_is_not(client, db, provider, admin, operator):
    secret, _ = enable(client, admin)
    switch(client, db, provider, True, secret)
    told = db.scalars(
        select(Notification.user_id).where(
            Notification.event_type == "provider.two_factor_required"
        )
    ).all()
    assert told == [operator.id]


def test_switching_it_off_lets_everyone_back_in(client, db, provider, admin, operator):
    secret, _ = enable(client, admin)
    switch(client, db, provider, True, secret)
    r = switch(client, db, provider, False, secret)
    assert r.status_code == 200 and r.json()["require"] is False
    login(client, operator)
    assert client.get(staff_route(provider)).status_code == 200


def test_operators_cannot_see_or_change_it(client, db, provider, admin, operator):
    login(client, operator)
    assert client.get(url(provider)).status_code == 403
    assert client.put(url(provider), json={"require": True}).status_code == 403


def test_other_providers_are_not_affected(client, db, make_user, provider, admin, operator):
    other = Organization(kind=OrgKind.PROVIDER, name="Sports Center")
    db.add(other)
    db.flush()
    _join(db, operator, other, Role.PROVIDER_OPERATOR)
    secret, _ = enable(client, admin)
    switch(client, db, provider, True, secret)
    login(client, operator)
    assert client.get(staff_route(provider)).status_code == 403
    assert client.get(staff_route(other)).status_code == 200


def test_staff_cannot_turn_off_their_own_two_factor_while_it_is_required(
    client, db, provider, admin
):
    secret, _ = enable(client, admin)
    switch(client, db, provider, True, secret)
    body = {
        "password": PASSWORD,
        "action": "auth.totp.disable",
        "target": str(admin.id),
        "totp_code": fresh_code(db, secret),
    }
    assert client.post("/api/v1/auth/reauth", json=body).status_code == 204
    r = client.delete("/api/v1/auth/totp")
    assert r.status_code == 409 and "Clubs Union" in r.json()["detail"]
    assert client.get("/api/v1/auth/totp").json()["enabled"] is True
