from pydantic import BaseModel, ConfigDict


class UserOut(BaseModel):
    """Never add password_hash, TOTP secrets or session data here (AUTH-USER-06)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    student_id: str
    is_platform_admin: bool
