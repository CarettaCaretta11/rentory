"""Signup (D1). SRS: AUTH-USER-07..10, SEC-POLICY-01..07, BR-ACCOUNT-01."""

import re
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.auth.models import AuthFailure, SignupCode, SignupTicket, User
from app.auth.service import (
    FieldError,
    clean_name,
    clean_student_id,
    complete_signup,
    issue_signup_code,
    validate_password,
    verify_signup_code,
)
from app.notifications.models import EmailOutbox
from app.orgs.models import Membership, Organization, OrgKind, Role

EMAIL = "dat.nguyen@kaist.ac.kr"
NAME = "Nguyen Dat"


@pytest.mark.parametrize(
    "password",
    [
        "correct horse battery staple",
        "zk7#Lq9!vT2@",  # exactly 12
        "zk7#Lq9!vT2@xP4m" * 8,  # exactly 128
        "purple-D4T-monkey-tea",  # a 2-letter name piece is not checked
    ],
)
def test_password_accepted(password):  # SEC-POLICY-02
    validate_password(password, email=EMAIL, name=NAME)


@pytest.mark.parametrize(
    "password",
    [
        "short",
        "x" * 129,
        "123456789012",  # digits only
        "q1w2e3r4t5y6",  # on the common list
        "iloveyou1234",
        "passwordpassword",
        "xx-dat.nguyen-2026",  # contains the email local part
        "Nguyen Dat loves tea",  # contains the name
        "nguyendat!!2026",  # contains one word of the name
        "ngUy3n-purple-tea",  # l33t variant of the name
    ],
)
def test_password_rejected(password):  # SEC-POLICY-02/03
    with pytest.raises(FieldError) as exc:
        validate_password(password, email=EMAIL, name=NAME)
    assert exc.value.field == "password"


def test_name_and_student_id_are_trimmed():  # BR-ACCOUNT-01
    assert clean_name("  Dat  ") == "Dat"
    assert clean_student_id(" 20260001 ") == "20260001"


@pytest.mark.parametrize("raw", ["", "   ", "x" * 31])
def test_bad_name_rejected(raw):
    with pytest.raises(FieldError):
        clean_name(raw)


@pytest.mark.parametrize("raw", ["", "   ", "x" * 21])
def test_bad_student_id_rejected(raw):
    with pytest.raises(FieldError):
        clean_student_id(raw)


# --- Signup flow -----------------------------------------------------------------------------

PASSWORD = "correct horse battery staple"


def emailed_code(db, email=EMAIL) -> str:
    """The code is stored hashed, so tests read it from the queued email."""
    mail = db.query(EmailOutbox).filter_by(to_email=email).order_by(EmailOutbox.id.desc()).first()
    return re.search(r"\b\d{6}\b", mail.body).group()


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def age(db, model, **delta) -> None:
    """Pretend time passed: move every timestamp of `model` rows into the past."""
    for row in db.query(model).all():
        for col in ("created_at", "expires_at"):
            if hasattr(row, col):
                setattr(row, col, getattr(row, col) - timedelta(**delta))
    db.flush()


def get_ticket(db, email=EMAIL) -> str:
    issue_signup_code(db, email)
    return verify_signup_code(db, email, emailed_code(db))


def finish(db, ticket, **overrides) -> User:
    data = {"name": NAME, "student_id": "20260001", "password": PASSWORD, "accept_terms": True}
    return complete_signup(db, ticket=ticket, **{**data, **overrides})


def rejected_field(fn, *args, **kw) -> str:
    with pytest.raises(FieldError) as exc:
        fn(*args, **kw)
    return exc.value.field


def http_status(fn, *args, **kw) -> int:
    with pytest.raises(HTTPException) as exc:
        fn(*args, **kw)
    return exc.value.status_code


def test_signup_creates_user_and_personal_org(db):  # AUTH-USER-09
    user = finish(db, get_ticket(db, "  Dat.Nguyen@KAIST.ac.kr "))
    assert user.email == EMAIL  # normalized (SEC-POLICY-01)
    assert user.terms_version and user.terms_accepted_at
    m = db.query(Membership).filter_by(user_id=user.id).one()
    org = db.get(Organization, m.organization_id)
    assert (m.role, org.kind) == (Role.OWNER, OrgKind.PERSONAL)


def test_non_kaist_email_rejected(db):  # SEC-POLICY-01
    assert rejected_field(issue_signup_code, db, "dat@gmail.com") == "email"
    assert db.query(SignupCode).count() == 0


def test_code_expires_after_10_minutes(db):  # SEC-POLICY-05
    issue_signup_code(db, EMAIL)
    code = emailed_code(db)
    age(db, SignupCode, minutes=10)  # exactly at the deadline = expired
    assert rejected_field(verify_signup_code, db, EMAIL, code) == "code"


def test_resend_keeps_deadline_and_kills_old_code(db):  # SEC-POLICY-05/06
    issue_signup_code(db, EMAIL)
    old = emailed_code(db)
    age(db, SignupCode, minutes=2)
    deadline = db.query(SignupCode).one().expires_at
    issue_signup_code(db, EMAIL)
    new = emailed_code(db)
    assert db.query(SignupCode).order_by(SignupCode.id.desc()).first().expires_at == deadline
    if old != new:  # 1 in a million: the same digits again
        assert rejected_field(verify_signup_code, db, EMAIL, old) == "code"
    assert verify_signup_code(db, EMAIL, new)


def test_issue_rate_limit(db):  # SEC-POLICY-06
    issue_signup_code(db, EMAIL)
    assert http_status(issue_signup_code, db, EMAIL) == 429  # second within 60 s
    age(db, SignupCode, seconds=61)
    issue_signup_code(db, EMAIL)
    age(db, SignupCode, seconds=61)
    issue_signup_code(db, EMAIL)
    age(db, SignupCode, seconds=61)
    assert http_status(issue_signup_code, db, EMAIL) == 429  # fourth within 60 min
    age(db, SignupCode, minutes=60)
    issue_signup_code(db, EMAIL)


def test_five_wrong_codes_end_the_process(db):  # SEC-POLICY-07
    issue_signup_code(db, EMAIL)
    code = emailed_code(db)
    for _ in range(5):
        assert rejected_field(verify_signup_code, db, EMAIL, wrong(code)) == "code"
    assert rejected_field(verify_signup_code, db, EMAIL, code) == "code"  # even the right one


def test_resend_does_not_reset_failure_count(db):  # SEC-POLICY-07
    issue_signup_code(db, EMAIL)
    for _ in range(4):
        rejected_field(verify_signup_code, db, EMAIL, wrong(emailed_code(db)))
    age(db, SignupCode, seconds=61)
    issue_signup_code(db, EMAIL)
    code = emailed_code(db)
    rejected_field(verify_signup_code, db, EMAIL, wrong(code))  # 5th failure of the process
    assert rejected_field(verify_signup_code, db, EMAIL, code) == "code"


def test_ten_failures_lock_for_ten_minutes(db):  # SEC-POLICY-07
    for _ in range(2):
        issue_signup_code(db, EMAIL)
        code = emailed_code(db)
        for _ in range(5):
            rejected_field(verify_signup_code, db, EMAIL, wrong(code))
        age(db, SignupCode, seconds=61)
    issue_signup_code(db, EMAIL)
    code = emailed_code(db)
    assert http_status(verify_signup_code, db, EMAIL, code) == 429  # even the right code
    assert db.query(AuthFailure).count() == 10  # attempts during the lock aren't recorded
    age(db, AuthFailure, minutes=10)
    assert verify_signup_code(db, EMAIL, code)


def test_existing_account_is_not_revealed(db, make_user):  # AUTH-USER-07
    make_user(email=EMAIL)
    issue_signup_code(db, EMAIL)  # no error, same as for a new email
    mail = db.query(EmailOutbox).filter_by(to_email=EMAIL).one()
    assert not re.search(r"\b\d{6}\b", mail.body)
    assert http_status(issue_signup_code, db, EMAIL) == 429  # same rate limit too


def test_duplicate_email_at_completion(db, make_user):  # BR-ACCOUNT-01
    ticket = get_ticket(db)
    make_user(email=EMAIL)
    assert http_status(finish, db, ticket) == 409


def test_missing_consent_rejected(db):  # client QA #5
    ticket = get_ticket(db)
    assert rejected_field(finish, db, ticket, accept_terms=False) == "accept_terms"
    assert db.query(User).filter_by(email=EMAIL).count() == 0


def test_ticket_survives_a_field_error_but_is_single_use(db):  # AUTH-USER-08
    ticket = get_ticket(db)
    assert rejected_field(finish, db, ticket, password="123456789012") == "password"
    finish(db, ticket)
    assert rejected_field(finish, db, ticket) == "signup_ticket"


def test_ticket_expires_after_10_minutes(db):  # SEC-POLICY-05
    ticket = get_ticket(db)
    age(db, SignupTicket, minutes=10)
    assert rejected_field(finish, db, ticket) == "signup_ticket"


# --- Signup endpoints ------------------------------------------------------------------------

API = "/api/v1/auth"
FORM = {"name": NAME, "student_id": "20260001", "password": PASSWORD, "accept_terms": True}


def api_ticket(client, db) -> str:
    assert client.post(f"{API}/signup/code", json={"email": EMAIL}).status_code == 202
    r = client.post(f"{API}/signup/verify", json={"email": EMAIL, "code": emailed_code(db)})
    assert r.status_code == 200, r.text
    return r.json()["signup_ticket"]


def test_api_signup_logs_the_new_user_in(client, db):  # AUTH-USER-09/10
    r = client.post(
        f"{API}/signup/complete", json={"signup_ticket": api_ticket(client, db), **FORM}
    )
    assert r.status_code == 201, r.text
    assert r.json()["email"] == EMAIL
    assert "password" not in r.text  # no hash, no secrets (AUTH-USER-06)
    me = client.get(f"{API}/me")  # the session cookie from signup works
    assert me.status_code == 200 and me.json()["id"] == r.json()["id"]


def test_api_errors_name_the_field(client, db):
    r = client.post(f"{API}/signup/code", json={"email": "dat@gmail.com"})
    assert (r.status_code, r.json()["detail"]["field"]) == (400, "email")

    client.post(f"{API}/signup/code", json={"email": EMAIL})
    r = client.post(f"{API}/signup/verify", json={"email": EMAIL, "code": wrong(emailed_code(db))})
    assert (r.status_code, r.json()["detail"]["field"]) == (400, "code")


def test_api_missing_consent_is_400(client, db):  # client QA #5
    form = {k: v for k, v in FORM.items() if k != "accept_terms"}
    r = client.post(
        f"{API}/signup/complete", json={"signup_ticket": api_ticket(client, db), **form}
    )
    assert (r.status_code, r.json()["detail"]["field"]) == (400, "accept_terms")
    assert client.get(f"{API}/me").status_code == 401  # no account, no session


def test_api_resend_too_soon_is_429(client):  # SEC-POLICY-06
    assert client.post(f"{API}/signup/code", json={"email": EMAIL}).status_code == 202
    assert client.post(f"{API}/signup/code", json={"email": EMAIL}).status_code == 429


def test_api_existing_account_gets_the_same_202(client, make_user):  # AUTH-USER-07
    make_user(email=EMAIL)
    assert client.post(f"{API}/signup/code", json={"email": EMAIL}).status_code == 202
