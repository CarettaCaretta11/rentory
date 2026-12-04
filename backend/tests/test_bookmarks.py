"""S9: organization bookmarks (ORG-BOOKMARK-01..06, BR-BOOKMARK-01)."""

import pytest

from app.catalog.models import Category, ItemType, LendingTarget
from app.orgs import bookmarks as service
from app.orgs.models import Bookmark, OrgKind, OrgStatus, Role
from tests.conftest import login
from tests.test_loans_review import _join, _org


def _item(db, provider, name, *, public=True):
    category = Category(provider_id=provider.id, name=f"Cat {name}")
    db.add(category)
    db.flush()
    item = ItemType(
        provider_id=provider.id,
        category_id=category.id,
        name=name,
        description="x",
        lending_target=LendingTarget.BOTH,
        is_public=public,
    )
    db.add(item)
    db.flush()
    return item


@pytest.fixture
def s(db, make_user):
    clubs = _org(db, OrgKind.PROVIDER, "Clubs Union")
    sports = _org(db, OrgKind.PROVIDER, "Sports Center")
    club = _org(db, OrgKind.GROUP, "Hiking Club")
    users = {}
    for role in (Role.OWNER, Role.ADMIN, Role.EDITOR, Role.VIEWER):
        users[role] = make_user()
        _join(db, users[role], club, role)
    return dict(
        clubs=clubs,
        sports=sports,
        club=club,
        users=users,
        tent=_item(db, clubs, "Tent"),
        chair=_item(db, clubs, "Chair"),
        ball=_item(db, sports, "Tent"),  # same name, other provider (ORG-BOOKMARK-02)
    )


def url(s, bookmark_id=None):
    base = f"/api/v1/orgs/{s['club'].id}/bookmarks"
    return f"{base}/{bookmark_id}" if bookmark_id else base


def add(client, s, item):
    return client.post(url(s), json={"item_type_id": item.id})


def test_editor_adds_lists_and_deletes(client, s):
    login(client, s["users"][Role.EDITOR])
    r = add(client, s, s["tent"])
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["item_name"], body["provider_name"], body["available"]) == (
        "Tent",
        "Clubs Union",
        True,
    )
    add(client, s, s["chair"])
    add(client, s, s["ball"])  # same name at another provider is a different bookmark

    page = client.get(url(s)).json()
    assert [b["item_type_id"] for b in page["items"]] == [
        s["ball"].id,
        s["chair"].id,
        s["tent"].id,
    ]  # newest first
    assert (page["total"], page["count"], page["limit"]) == (3, 3, 200)

    only_clubs = client.get(url(s), params={"provider_id": s["clubs"].id}).json()
    assert {b["item_type_id"] for b in only_clubs["items"]} == {s["tent"].id, s["chair"].id}
    assert only_clubs["count"] == 3
    one = client.get(url(s), params={"item_type_id": s["tent"].id}).json()["items"]
    assert [b["id"] for b in one] == [body["id"]]

    assert client.delete(url(s, body["id"])).status_code == 204
    assert client.get(url(s)).json()["total"] == 2


def test_duplicates_are_refused(client, s):
    login(client, s["users"][Role.EDITOR])
    assert add(client, s, s["tent"]).status_code == 201
    r = add(client, s, s["tent"])
    assert r.status_code == 409
    assert "already bookmarked" in r.json()["detail"]


@pytest.mark.parametrize("role", [Role.OWNER, Role.ADMIN, Role.EDITOR])
def test_editing_roles_can_change(client, s, role):
    login(client, s["users"][role])
    assert add(client, s, s["tent"]).status_code == 201


def test_viewer_can_only_look(client, db, s):
    db.add(
        Bookmark(borrower_org_id=s["club"].id, provider_id=s["clubs"].id, item_type_id=s["tent"].id)
    )
    db.flush()
    login(client, s["users"][Role.VIEWER])
    page = client.get(url(s)).json()
    assert page["total"] == 1
    assert add(client, s, s["chair"]).status_code == 403
    assert client.delete(url(s, page["items"][0]["id"])).status_code == 403


def test_bookmarks_are_per_organization(client, db, make_user, s):
    login(client, s["users"][Role.EDITOR])
    mine = add(client, s, s["tent"]).json()
    outsider = make_user()
    other_club = _org(db, OrgKind.GROUP, "Chess Club")
    _join(db, outsider, other_club, Role.OWNER)
    login(client, outsider)
    assert client.get(url(s)).status_code == 404  # not a member
    other = f"/api/v1/orgs/{other_club.id}/bookmarks"
    assert client.get(other).json()["total"] == 0
    assert client.delete(f"{other}/{mine['id']}").status_code == 404
    assert client.post(other, json={"item_type_id": s["tent"].id}).status_code == 201


def test_personal_organization_has_its_own(client, db, make_user, s):
    me = make_user()
    personal = _org(db, OrgKind.PERSONAL, "Me")
    _join(db, me, personal, Role.OWNER)
    login(client, me)
    r = client.post(f"/api/v1/orgs/{personal.id}/bookmarks", json={"item_type_id": s["tent"].id})
    assert r.status_code == 201


def test_only_public_items_can_be_added(client, db, s):
    login(client, s["users"][Role.EDITOR])
    hidden = _item(db, s["clubs"], "Secret", public=False)
    assert add(client, s, hidden).status_code == 404
    s["sports"].is_public = False
    db.flush()
    assert add(client, s, s["ball"]).status_code == 404
    assert client.post(url(s), json={"item_type_id": 999999}).status_code == 404


def test_unavailable_entries_stay_but_are_marked(client, db, s):
    login(client, s["users"][Role.EDITOR])
    add(client, s, s["tent"])
    add(client, s, s["ball"])
    s["tent"].is_public = False
    s["sports"].status = OrgStatus.TERMINATED
    db.flush()
    page = client.get(url(s)).json()
    assert [(b["available"], b["photo_url"]) for b in page["items"]] == [(False, None)] * 2
    for b in page["items"]:  # an editor can still clean them up (ORG-BOOKMARK-05)
        assert client.delete(url(s, b["id"])).status_code == 204


def test_limit_of_200(client, db, s, monkeypatch):
    monkeypatch.setattr(service, "BOOKMARK_LIMIT", 2)
    login(client, s["users"][Role.EDITOR])
    assert add(client, s, s["tent"]).status_code == 201
    assert add(client, s, s["chair"]).status_code == 201
    r = add(client, s, s["ball"])
    assert r.status_code == 409
    assert "Remove one first" in r.json()["detail"]


def test_pages_of_20(client, db, s):
    for i in range(23):
        item = _item(db, s["clubs"], f"Item {i}")
        db.add(
            Bookmark(borrower_org_id=s["club"].id, provider_id=s["clubs"].id, item_type_id=item.id)
        )
    db.flush()
    login(client, s["users"][Role.VIEWER])
    assert len(client.get(url(s)).json()["items"]) == 20
    assert len(client.get(url(s), params={"page": 2}).json()["items"]) == 3


def test_kept_when_the_author_leaves(client, db, s):
    """BR-BOOKMARK-01: a shared bookmark isn't deleted because its author leaves."""
    editor = s["users"][Role.EDITOR]
    login(client, editor)
    add(client, s, s["tent"])
    db.delete(editor)
    db.flush()
    login(client, s["users"][Role.VIEWER])
    assert client.get(url(s)).json()["total"] == 1
