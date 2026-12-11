from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.auth.models import AccountState


class UserOut(BaseModel):
    """Never add password_hash, TOTP secrets or session data here (AUTH-USER-06)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    student_id: str
    is_platform_admin: bool
    email_notifications: bool
    # "withdrawal_pending" = the account is being deleted; the app then only offers to
    # keep it (until `withdrawal_deadline`) or to log out (D9).
    account_state: AccountState
    withdrawal_deadline: datetime | None


class WithdrawalCheck(BaseModel):
    """What deleting the account would do right now (AUTH-USER-15/16)."""

    blockers: list[str]  # non-empty = the request is refused until these are settled
    will_cancel: list[str]  # numbers of personal reservations before pickup
    will_leave: list[str]  # names of the clubs and providers the user leaves
    grace_hours: int


class LoginStepOut(BaseModel):
    """Answer 202 of POST /auth/login: the password was right, but this browser is not
    remembered, so a code was emailed. Send it to POST /auth/login/verify (D7)."""

    step: str = "email_code"  # or "totp": the authenticator code comes first (D3)


class LoginTotpIn(BaseModel):
    """The 6-digit code from the authenticator app, or an 8-digit recovery code."""

    code: str = Field(max_length=20)


class LoginVerifyIn(BaseModel):
    code: str = Field(max_length=20)
    remember: bool = False  # trust this browser for 90 days (SEC-POLICY-15)


class TrustedDeviceOut(BaseModel):
    """One remembered browser. No IP address, location or browser name (SEC-POLICY-15)."""

    id: int
    created_at: datetime
    expires_at: datetime
    current: bool  # the browser this request came from


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1000)


# Signup (D1). The max_length values only cap the request size; the real rules (and their
# error messages) live in app/auth/service.py so they come back as 400s naming the field.


class SignupCodeIn(BaseModel):
    email: str = Field(max_length=320)


class SignupVerifyIn(BaseModel):
    email: str = Field(max_length=320)
    code: str = Field(max_length=32)


class SignupTicketOut(BaseModel):
    signup_ticket: str


class SignupCompleteIn(BaseModel):
    signup_ticket: str = Field(max_length=200)
    name: str = Field(max_length=200)
    student_id: str = Field(max_length=200)
    password: str = Field(max_length=1000)
    accept_terms: bool = False  # missing or false -> 400 from the service, not a 422


class ReauthIn(BaseModel):
    password: str = Field(max_length=1000)
    # Needed only when the account has two-factor authentication on: the 6-digit app code
    # or an 8-digit recovery code (SEC-POLICY-14).
    totp_code: str | None = Field(default=None, max_length=20)
    action: str = Field(min_length=1, max_length=50)
    target: str = Field(min_length=1, max_length=100)


# Profile, password and sessions (D6). Rules and messages live in app/auth/service.py.


class ProfileIn(BaseModel):
    """Only these two fields can be edited (AUTH-USER-04): anything else sent is ignored."""

    name: str | None = Field(default=None, max_length=200)
    student_id: str | None = Field(default=None, max_length=200)


class PasswordChangeIn(BaseModel):
    new_password: str = Field(max_length=1000)


class SessionOut(BaseModel):
    """One of the user's own sessions. No IP address, location or token (AUTH-SESSION-06)."""

    id: int
    created_at: datetime
    last_active_at: datetime
    expires_at: datetime  # whichever comes first: the idle timeout or the 12 h limit
    current: bool  # the session this request came from


class NotificationSettingsIn(BaseModel):
    """Per-account channel settings (MAIL-PREF-01). Only email: web push is not offered
    (client QA #3: email is the channel we rely on)."""

    email_notifications: bool


# Password reset (D8).


class PasswordResetRequestIn(BaseModel):
    email: str = Field(max_length=320)


class PasswordResetConfirmIn(BaseModel):
    token: str = Field(max_length=200)
    new_password: str = Field(max_length=1000)


# Two-factor authentication (D3).


class TotpStatusOut(BaseModel):
    enabled: bool
    activated_at: datetime | None
    recovery_codes_remaining: int


class TotpSetupOut(BaseModel):
    """Shown once, while the setup is pending. The secret is never returned again."""

    secret: str  # Base32, for typing into the app by hand
    otpauth_uri: str
    qr_svg: str  # the same URI as an SVG image
    expires_at: datetime


class TotpActivateIn(BaseModel):
    code: str = Field(max_length=32)


class RecoveryCodesOut(BaseModel):
    """Plain recovery codes. Shown once: only their hashes are kept."""

    recovery_codes: list[str]
