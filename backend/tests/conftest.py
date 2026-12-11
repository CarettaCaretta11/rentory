"""Test setup: a separate database (TEST_DATABASE_URL), wiped and recreated once per run,
and every test runs inside a transaction that is rolled back afterwards."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.auth.models import User
from app.auth.service import hash_password
from app.core.config import settings
from app.core.db import PG_CONNECT_ARGS, Base, get_db
from app.main import app
from app.orgs.service import create_personal_org


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(settings.test_database_url, connect_args=PG_CONNECT_ARGS)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine) -> Iterator[Session]:
    conn = engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    yield session
    session.close()
    trans.rollback()
    conn.close()


@pytest.fixture
def client(db: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app, headers={"X-Rentory-CSRF": "1"}) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def one_step_login(monkeypatch):
    """Password logins in tests finish in one step. tests/test_new_device.py turns the
    emailed-code step (D7) back on."""
    monkeypatch.setattr(settings, "new_device_email_check", False)


@pytest.fixture
def make_user(db: Session):
    counter = iter(range(1, 10_000))

    def _make(**kw) -> User:
        n = next(counter)
        u = User(
            email=kw.pop("email", f"user{n}@kaist.ac.kr"),
            name=kw.pop("name", f"User {n}"),
            student_id=kw.pop("student_id", f"2026{n:04d}"),
            password_hash=hash_password("test-password-123"),
            **kw,
        )
        db.add(u)
        db.flush()
        create_personal_org(db, u)
        db.flush()
        return u

    return _make


def login(client: TestClient, user: User) -> None:
    """Log the test client in as `user` via the dev endpoint."""
    r = client.post(f"/api/v1/dev/login-as/{user.id}")
    assert r.status_code == 200, r.text
