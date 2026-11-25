"""Login and session limit (D2). SRS: AUTH-SESSION-02/03/05, SEC-POLICY-11/13."""

from datetime import timedelta

from app.auth.models import AccountState, AuthFailure, UserSession
from app.auth.service import create_session, resolve_session
from app.core.time import utcnow
from app.notifications.models import EmailOutbox

API = "/api/v1/auth"
EMAIL = "dat@kaist.ac.kr"
PASSWORD = "test-password-123"  # what the make_user fixture sets


def attempt(client, password=PASSWORD, email=EMAIL):
    return client.post(f"{API}/login", json={"email": email, "password": password})


def fail(client, times, email=EMAIL) -> list[int]:
    return [attempt(client, "wrong-password", email).status_code for _ in range(times)]


def age_failures(db, **delta) -> None:
    """Pretend time passed: move every recorded failure into the past."""
    for row in db.query(AuthFailure).all():
        row.created_at -= timedelta(**delta)
    db.flush()


# --- Login -------------------------------------------------------------------------------------


def test_login_sets_a_working_session_cookie(client, make_user):  # AUTH-SESSION-03
    user = make_user(email=EMAIL)
    r = attempt(client)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == user.id
    assert "password" not in r.text
    assert client.get(f"{API}/me").json()["email"] == EMAIL


def test_login_normalizes_the_email(client, make_user):  # SEC-POLICY-01
    make_user(email=EMAIL)
    assert attempt(client, email="  Dat@KAIST.ac.kr ").status_code == 200


def test_wrong_email_and_wrong_password_look_the_same(client, make_user):
    make_user(email=EMAIL)
    wrong_password = attempt(client, "wrong-password")
    wrong_email = attempt(client, email="nobody@kaist.ac.kr")
    assert wrong_password.status_code == wrong_email.status_code == 401
    assert wrong_password.json() == wrong_email.json()
    assert client.get(f"{API}/me").status_code == 401


def test_inactive_account_gets_the_generic_error(client, make_user):
    make_user(email=EMAIL, account_state=AccountState.DELETED)
    assert attempt(client).status_code == 401


# --- Lockout (SEC-POLICY-11) -------------------------------------------------------------------


def test_fifth_failure_starts_a_60_second_lock(client, db, make_user):
    make_user(email=EMAIL)
    assert fail(client, 5) == [401] * 5
    assert attempt(client).status_code == 429  # even the right password is refused

    age_failures(db, seconds=59)
    assert attempt(client).status_code == 429
    age_failures(db, seconds=1)  # 60 s after the 5th failure: the lock is over (end excluded)
    assert attempt(client).status_code == 200


def test_requests_during_the_lock_do_not_extend_it(client, db, make_user):
    make_user(email=EMAIL)
    fail(client, 5)
    assert fail(client, 3) == [429] * 3
    assert db.query(AuthFailure).filter_by(kind="password").count() == 5  # nothing recorded
    age_failures(db, seconds=60)
    assert attempt(client).status_code == 200


def test_after_the_lock_that_batch_no_longer_counts(client, db, make_user):
    make_user(email=EMAIL)
    fail(client, 5)
    age_failures(db, seconds=60)
    assert fail(client, 4) == [401] * 4  # a fresh count: 4 more failures do not lock
    assert fail(client, 2) == [401, 429]  # the 5th does


def test_failures_older_than_15_minutes_do_not_count(client, db, make_user):
    make_user(email=EMAIL)
    fail(client, 4)
    age_failures(db, minutes=15)
    assert fail(client, 4) == [401] * 4
    assert attempt(client).status_code == 200


def test_successful_login_resets_the_count(client, db, make_user):
    make_user(email=EMAIL)
    fail(client, 4)
    assert attempt(client).status_code == 200
    assert db.query(AuthFailure).count() == 0
    assert fail(client, 4) == [401] * 4


def test_lock_does_not_end_existing_sessions(client, make_user):  # AUTH-SESSION-02
    make_user(email=EMAIL)
    assert attempt(client).status_code == 200
    fail(client, 5)
    assert attempt(client).status_code == 429
    assert client.get(f"{API}/me").status_code == 200


def test_lock_is_per_email(client, make_user):
    make_user(email=EMAIL)
    make_user(email="son@kaist.ac.kr")
    fail(client, 5)
    assert attempt(client, email="son@kaist.ac.kr").status_code == 200


def test_unknown_email_is_limited_the_same_way(client, db):
    assert fail(client, 6, email="nobody@kaist.ac.kr") == [401] * 5 + [429]
    assert db.query(EmailOutbox).count() == 0  # nobody to notify


def test_lock_emails_the_account_owner_once(client, db, make_user):  # AUTH-NOTICE-03
    make_user(email=EMAIL)
    fail(client, 7)
    mails = db.query(EmailOutbox).filter_by(to_email=EMAIL).all()
    assert len(mails) == 1 and "failed login" in mails[0].subject


# --- Session limit (SEC-POLICY-13, AUTH-SESSION-05) --------------------------------------------


def live(db, token) -> bool:
    return resolve_session(db, token, touch=False) is not None


NOW = utcnow()  # one base time, so "equal activity" really is equal


def set_times(db, token_index, sessions, *, active_ago=0, created_ago=0) -> None:
    s = sessions[token_index]
    s.last_active_at = NOW - timedelta(minutes=active_ago)
    s.created_at = NOW - timedelta(minutes=created_ago)
    db.flush()


def test_sixth_login_ends_the_session_with_the_oldest_activity(db, make_user):
    user = make_user()
    tokens = [create_session(db, user) for _ in range(5)]
    sessions = db.query(UserSession).order_by(UserSession.id).all()
    for i in range(5):
        set_times(db, i, sessions, active_ago=10, created_ago=50 - i)
    set_times(db, 2, sessions, active_ago=30, created_ago=1)  # newest, but idle the longest

    sixth = create_session(db, user)
    assert [live(db, t) for t in tokens] == [True, True, False, True, True]
    assert live(db, sixth)


def test_equal_activity_ends_the_oldest_created(db, make_user):
    user = make_user()
    tokens = [create_session(db, user) for _ in range(5)]
    sessions = db.query(UserSession).order_by(UserSession.id).all()
    for i in range(5):
        set_times(db, i, sessions, active_ago=10, created_ago=20)
    set_times(db, 3, sessions, active_ago=10, created_ago=40)

    create_session(db, user)
    assert [live(db, t) for t in tokens] == [True, True, True, False, True]


def test_dead_sessions_do_not_use_up_the_limit(db, make_user):
    user = make_user()
    tokens = [create_session(db, user) for _ in range(5)]
    sessions = db.query(UserSession).order_by(UserSession.id).all()
    sessions[0].revoked_at = utcnow()  # logged out
    set_times(db, 1, sessions, active_ago=181)  # idle for more than 3 h
    db.flush()

    create_session(db, user)
    assert [live(db, t) for t in tokens[2:]] == [True, True, True]


def test_limit_is_per_account(db, make_user):
    a, b = make_user(), make_user()
    a_tokens = [create_session(db, a) for _ in range(5)]
    create_session(db, b)
    assert all(live(db, t) for t in a_tokens)
