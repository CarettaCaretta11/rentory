"""GET /orgs/mine (S1): the data behind the "Acting as" selector."""

from app.orgs.models import Membership, Organization, OrgKind, OrgStatus, Role
from tests.conftest import login

URL = "/api/v1/orgs/mine"


def _org(db, kind, name, status=OrgStatus.ACTIVE):
    org = Organization(kind=kind, name=name, status=status)
    db.add(org)
    db.flush()
    return org


def _join(db, user, org, role):
    db.add(Membership(user_id=user.id, organization_id=org.id, role=role))
    db.flush()


def test_requires_login(client):
    assert client.get(URL).status_code == 401


def test_new_user_sees_only_personal_org(client, make_user):
    u = make_user(name="Alice")
    login(client, u)
    body = client.get(URL).json()
    assert len(body) == 1
    assert body[0]["org"]["kind"] == "personal"
    assert body[0]["role"] == "owner"


def test_personal_first_then_groups_then_providers_by_name(client, db, make_user):
    u = make_user()
    _join(db, u, _org(db, OrgKind.PROVIDER, "Clubs Union"), Role.PROVIDER_OPERATOR)
    _join(db, u, _org(db, OrgKind.GROUP, "zeta club"), Role.EDITOR)
    _join(db, u, _org(db, OrgKind.GROUP, "Alpha Club"), Role.VIEWER)
    login(client, u)
    body = client.get(URL).json()
    assert [(e["org"]["kind"], e["role"]) for e in body] == [
        ("personal", "owner"),
        ("group", "viewer"),  # "Alpha Club" sorts before "zeta club" ignoring case
        ("group", "editor"),
        ("provider", "provider_operator"),
    ]


def test_terminated_and_pending_orgs_hidden(client, db, make_user):
    u = make_user()
    _join(db, u, _org(db, OrgKind.GROUP, "Gone", OrgStatus.TERMINATED), Role.OWNER)
    _join(db, u, _org(db, OrgKind.GROUP, "Waiting", OrgStatus.PENDING_APPROVAL), Role.OWNER)
    login(client, u)
    assert [e["org"]["kind"] for e in client.get(URL).json()] == ["personal"]


def test_only_own_memberships_no_private_fields(client, db, make_user):
    me, other = make_user(), make_user()
    _join(db, other, _org(db, OrgKind.GROUP, "Not mine"), Role.OWNER)
    login(client, me)
    body = client.get(URL).json()
    assert [e["org"]["name"] for e in body] == [me.name]
    assert set(body[0]) == {"org", "role"}
    assert set(body[0]["org"]) == {"id", "name", "kind"}
