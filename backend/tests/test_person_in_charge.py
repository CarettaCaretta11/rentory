"""L10: change the person in charge (RES-REQUEST-08, BR-RES-03, ORG-MEMBER-08)."""

import pytest
from sqlalchemy import select

from app.auth.models import AccountState
from app.loans.models import LoanEvent, LoanEventKind
from app.loans.state import TransactionStatus
from app.notifications.models import Notification
from app.orgs.models import Role
from tests.conftest import login
from tests.test_loans_review import _join, build


@pytest.fixture
def s(db, make_user):
    s = build(db, make_user)  # pending reservation; the applicant (Editor) is in charge
    for role, name in ((Role.OWNER, "Owner"), (Role.ADMIN, "Admin"), (Role.EDITOR, "Eddie")):
        s[name] = make_user(name=name)
        _join(db, s[name], s["club"], role)
    s["Viewer"] = make_user(name="Viewer")
    _join(db, s["Viewer"], s["club"], Role.VIEWER)
    return s


def url(s, tail=""):
    return f"/api/v1/orgs/{s['club'].id}/reservations/{s['r'].number}/person-in-charge{tail}"


def change(client, s, user):
    return client.put(url(s), json={"user_id": user.id})


def test_current_person_hands_it_over(client, db, s):
    login(client, s["applicant"])
    r = change(client, s, s["Eddie"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["person_in_charge_id"], body["person_in_charge_name"]) == (s["Eddie"].id, "Eddie")
    assert body["can_change_person_in_charge"] is False  # no longer in charge, only an Editor
    db.refresh(s["r"])
    assert s["r"].person_in_charge_id == s["Eddie"].id
    assert s["r"].applicant_id == s["applicant"].id  # the applicant stays the same

    [event] = db.scalars(
        select(LoanEvent).where(LoanEvent.kind == LoanEventKind.PERSON_IN_CHARGE_CHANGED)
    ).all()
    assert (event.actor_id, event.comment) == (s["applicant"].id, "Applicant → Eddie")
    titles = db.scalars(
        select(Notification.title).where(Notification.user_id == s["Eddie"].id)
    ).all()
    assert any(s["r"].number in t for t in titles)


@pytest.mark.parametrize("who", ["Owner", "Admin"])
def test_owner_and_admin_can_change_it(client, s, who):
    login(client, s[who])
    assert change(client, s, s["Eddie"]).status_code == 200
    assert change(client, s, s[who]).status_code == 200  # can also take it themselves


def test_other_editors_and_viewers_cannot(client, s):
    login(client, s["Eddie"])
    r = change(client, s, s["Eddie"])
    assert r.status_code == 403
    login(client, s["Viewer"])
    assert change(client, s, s["Eddie"]).status_code == 403  # Viewers can't borrow at all


def test_only_active_editing_members_can_be_put_in_charge(client, db, make_user, s):
    login(client, s["Owner"])
    assert change(client, s, s["Viewer"]).status_code == 422
    outsider = make_user()
    assert change(client, s, outsider).status_code == 422
    s["Eddie"].account_state = AccountState.WITHDRAWAL_PENDING
    db.flush()
    assert change(client, s, s["Eddie"]).status_code == 422
    assert change(client, s, s["applicant"]).status_code == 409  # already in charge


def test_finished_reservations_cannot_change(client, db, s):
    s["r"].status = TransactionStatus.RETURNED
    db.flush()
    login(client, s["Owner"])
    r = change(client, s, s["Eddie"])
    assert r.status_code == 409
    detail = client.get(f"/api/v1/orgs/{s['club'].id}/reservations/{s['r'].number}").json()
    assert detail["can_change_person_in_charge"] is False


def test_works_while_on_loan(client, db, s):
    s["r"].status = TransactionStatus.ON_LOAN
    db.flush()
    login(client, s["Admin"])
    assert change(client, s, s["Eddie"]).status_code == 200


def test_candidates_list_active_editing_members(client, db, s):
    login(client, s["applicant"])
    got = client.get(url(s, "/candidates")).json()
    assert {c["name"] for c in got} == {"Applicant", "Owner", "Admin", "Eddie"}
    assert [c["name"] for c in got if c["is_current"]] == ["Applicant"]
    login(client, s["Viewer"])
    assert client.get(url(s, "/candidates")).status_code == 403


def test_detail_says_who_may_change_it(client, s):
    detail = f"/api/v1/orgs/{s['club'].id}/reservations/{s['r'].number}"
    login(client, s["applicant"])
    assert client.get(detail).json()["can_change_person_in_charge"] is True
    login(client, s["Eddie"])
    assert client.get(detail).json()["can_change_person_in_charge"] is False
    login(client, s["Owner"])
    assert client.get(detail).json()["can_change_person_in_charge"] is True


def test_other_organizations_reservations_are_not_found(client, db, make_user, s):
    other = build(db, make_user)
    login(client, s["Owner"])
    r = client.put(
        f"/api/v1/orgs/{s['club'].id}/reservations/{other['r'].number}/person-in-charge",
        json={"user_id": s["Eddie"].id},
    )
    assert r.status_code == 404
