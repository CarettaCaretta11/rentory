"""Password reset (D8). SRS: AUTH-USER-13, SEC-POLICY-05/06/19, AUTH-NOTICE-02/03."""

import re
from datetime import timedelta

import pytest

from app.auth.models import AccountState, PasswordReset
from app.auth.service import create_session, resolve_session
from app.notifications.models import EmailOutbox

API = "/api/v1/auth"
EMAIL = "dat@kaist.ac.kr"
OLD = "test-password-123"  # what the make_user fixture sets
NEW = "maple-anchor-violet-93"


def ask(client, email=EMAIL):
    return client.post(f"{API}/password-reset", json={"email": email})


def confirm(client, token, new_password=NEW):
    return client.post(
        f"{API}/password-reset/confirm", json={"token": token, "new_password": new_password}
    )


def emailed_token(db, email=EMAIL) -> str:
    """Only the hash is stored, so tests read the token from the queued email."""
    mail = (
        db.query(EmailOutbox)
        .filter(EmailOutbox.to_email == email, EmailOutbox.subject.contains("Reset your password"))
        .order_by(EmailOutbox.id.desc())
        .first()
    )
    return re.search(r"/reset-password\?token=([\w-]+)", mail.body).group(1)


def age(db, **delta) -> None:
    """Pretend time passed: move every reset request into the past."""
    for row in db.query(PasswordReset).all():
        row.created_at -= timedelta(**delta)
        row.expires_at -= timedelta(**delta)
    db.flush()


def login(client, password, email=EMAIL) -> int:
    return client.post(f"{API}/login", json={"email": email, "password": password}).status_code


def field(r) -> tuple[int, str]:
    return r.status_code, r.json()["detail"]["field"]


@pytest.fixture
def user(make_user):
    return make_user(email=EMAIL, name="Dat Nguyen")


# --- Requesting the link ------------------------------------------------------------------------


def test_reset_sets_a_new_password(client, db, user):  # AUTH-USER-13
    assert ask(client).status_code == 202
    assert confirm(client, emailed_token(db)).status_code == 204
    assert login(client, OLD) == 401
    assert login(client, NEW) == 200


def test_email_states_purpose_link_and_expiry_only(client, db, user):  # AUTH-NOTICE-02
    ask(client, "  Dat@KAIST.ac.kr ")  # normalized like everywhere else
    mail = db.query(EmailOutbox).filter_by(to_email=EMAIL).one()
    assert "Rentory" in mail.subject and "/reset-password?token=" in mail.body
    assert "10 minutes" in mail.body and OLD not in mail.body
    row = db.query(PasswordReset).one()
    assert emailed_token(db) not in (row.token_hash, row.email)  # only the hash is stored


def test_unknown_email_looks_the_same_and_sends_nothing(client, db, user):
    known, unknown = ask(client), ask(client, "nobody@kaist.ac.kr")
    assert (known.status_code, known.content) == (unknown.status_code, unknown.content)
    assert db.query(EmailOutbox).filter_by(to_email="nobody@kaist.ac.kr").count() == 0
    assert ask(client, "nobody@kaist.ac.kr").status_code == 429  # and is limited the same way


def test_non_kaist_address_is_a_field_error(client):
    assert field(ask(client, "dat@gmail.com")) == (400, "email")


@pytest.mark.parametrize(
    ("state", "emails"),
    [
        (AccountState.ACTIVE, 1),
        (AccountState.WITHDRAWAL_PENDING, 1),
        (AccountState.DELETION_IN_PROGRESS, 0),
        (AccountState.DELETED, 0),
    ],
)
def test_only_active_and_withdrawal_pending_get_a_link(client, db, make_user, state, emails):
    make_user(email=EMAIL, account_state=state)
    assert ask(client).status_code == 202
    assert db.query(EmailOutbox).count() == emails


def test_one_link_per_60_seconds(client, db, user):  # SEC-POLICY-06
    assert ask(client).status_code == 202
    assert ask(client).status_code == 429
    age(db, seconds=59)
    assert ask(client).status_code == 429
    age(db, seconds=1)
    assert ask(client).status_code == 202


def test_three_links_per_hour_including_the_first(client, db, user):  # SEC-POLICY-06
    for _ in range(3):
        assert ask(client).status_code == 202
        age(db, minutes=2)
    assert ask(client).status_code == 429
    age(db, minutes=54)  # the first request is now exactly 60 minutes old
    assert ask(client).status_code == 202


def test_a_new_link_invalidates_the_previous_one(client, db, user):  # SEC-POLICY-06
    ask(client)
    first = emailed_token(db)
    age(db, seconds=61)
    ask(client)
    second = emailed_token(db)
    assert first != second
    assert field(confirm(client, first)) == (400, "token")
    assert confirm(client, second).status_code == 204


# --- Using the link -----------------------------------------------------------------------------


def test_link_works_once(client, db, user):
    ask(client)
    token = emailed_token(db)
    assert confirm(client, token).status_code == 204
    assert field(confirm(client, token, "another-good-phrase-71")) == (400, "token")
    assert login(client, NEW) == 200


def test_link_expires_after_10_minutes(client, db, user):  # SEC-POLICY-05/19
    ask(client)
    token = emailed_token(db)
    age(db, minutes=9, seconds=59)
    assert field(confirm(client, token, "short")) == (400, "new_password")  # still alive
    age(db, seconds=1)  # exactly 10 minutes: expired (expiry excluded)
    assert field(confirm(client, token)) == (400, "token")
    assert login(client, OLD) == 200


def test_unknown_token_is_refused(client, user):
    assert field(confirm(client, "not-a-real-token")) == (400, "token")
    assert field(confirm(client, "")) == (400, "token")


def test_weak_password_keeps_the_link_usable(client, db, user):  # SEC-POLICY-02/03
    ask(client)
    token = emailed_token(db)
    for bad in ("short", "123456789012345", "dat-nguyen-is-here-99"):
        assert field(confirm(client, token, bad)) == (400, "new_password"), bad
    assert login(client, OLD) == 200  # nothing changed yet
    assert confirm(client, token).status_code == 204


def test_reset_ends_every_session_and_does_not_log_in(client, db, user):  # AUTH-USER-13
    tokens = [create_session(db, user), create_session(db, user)]
    ask(client)
    r = confirm(client, emailed_token(db))
    assert r.status_code == 204 and "set-cookie" not in r.headers
    assert all(resolve_session(db, t, touch=False) is None for t in tokens)
    assert client.get(f"{API}/me").status_code == 401


def test_reset_does_not_touch_other_accounts(client, db, user, make_user):
    someone = make_user()
    token = create_session(db, someone)
    ask(client)
    confirm(client, emailed_token(db))
    assert resolve_session(db, token, touch=False) is not None
    assert login(client, OLD, someone.email) == 200


def test_reset_emails_a_notice_without_secrets(client, db, user):  # AUTH-NOTICE-03
    ask(client)
    token = emailed_token(db)
    confirm(client, token)
    notice = db.query(EmailOutbox).filter(EmailOutbox.subject.contains("was changed")).one()
    assert notice.to_email == EMAIL
    assert NEW not in notice.body and token not in notice.body and "http" not in notice.body


def test_account_deleted_after_the_link_was_sent(client, db, user):
    ask(client)
    token = emailed_token(db)
    user.account_state = AccountState.DELETED
    db.flush()
    assert field(confirm(client, token)) == (400, "token")
