from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class UserOut(BaseModel):
    """Never add password_hash, TOTP secrets or session data here (AUTH-USER-06)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    student_id: str
    is_platform_admin: bool
    email_notifications: bool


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
