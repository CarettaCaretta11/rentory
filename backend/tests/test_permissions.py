"""require_org_role / require_provider_role behave as documented in app/orgs/deps.py."""

from typing import Annotated

import pytest
from fastapi import APIRouter, Depends

from app.main import app
from app.orgs.deps import require_org_role, require_provider_role
from app.orgs.models import CAN_BORROW, Membership, Organization, OrgKind, OrgStatus, Role
from tests.conftest import login

probe = APIRouter(prefix="/api/v1/_test")


@probe.get("/orgs/{org_id}/borrow")
def borrow_probe(org_id: int, m: Annotated[Membership, Depends(require_org_role(*CAN_BORROW))]):
    return {"role": m.role}


@probe.get("/providers/{provider_id}/ops")
def ops_probe(provider_id: int, m: Annotated[Membership, Depends(require_provider_role())]):
    return {"role": m.role}


app.include_router(probe)


@pytest.fixture
def club(db):
    org = Organization(kind=OrgKind.GROUP, name="Club", status=OrgStatus.ACTIVE)
    db.add(org)
    db.flush()
    return org


def _join(db, user, org, role):
    db.add(Membership(user_id=user.id, organization_id=org.id, role=role))
    db.flush()


def test_non_member_gets_404(client, make_user, club):
    login(client, make_user())
    assert client.get(f"/api/v1/_test/orgs/{club.id}/borrow").status_code == 404


def test_viewer_gets_403_editor_gets_200(client, db, make_user, club):
    viewer, editor = make_user(), make_user()
    _join(db, viewer, club, Role.VIEWER)
    _join(db, editor, club, Role.EDITOR)
    login(client, viewer)
    assert client.get(f"/api/v1/_test/orgs/{club.id}/borrow").status_code == 403
    login(client, editor)
    assert client.get(f"/api/v1/_test/orgs/{club.id}/borrow").json() == {"role": "editor"}


def test_terminated_org_hidden(client, db, make_user, club):
    owner = make_user()
    _join(db, owner, club, Role.OWNER)
    club.status = OrgStatus.TERMINATED
    db.flush()
    login(client, owner)
    assert client.get(f"/api/v1/_test/orgs/{club.id}/borrow").status_code == 404


def test_provider_role_not_usable_as_borrower_org(client, db, make_user):
    provider = Organization(kind=OrgKind.PROVIDER, name="Clubs Union", status=OrgStatus.ACTIVE)
    db.add(provider)
    db.flush()
    op = make_user()
    _join(db, op, provider, Role.PROVIDER_OPERATOR)
    login(client, op)
    assert client.get(f"/api/v1/_test/providers/{provider.id}/ops").status_code == 200
    # the same id used on a borrower route must not resolve (scopes are independent, BR-01)
    assert client.get(f"/api/v1/_test/orgs/{provider.id}/borrow").status_code == 404
