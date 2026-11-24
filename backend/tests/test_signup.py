"""Signup (D1). SRS: AUTH-USER-07..10, SEC-POLICY-01..07, BR-ACCOUNT-01."""

import pytest

from app.auth.service import FieldError, clean_name, clean_student_id, validate_password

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
