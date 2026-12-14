# Changed by client QA (Nov 20) #2: session idle timeout 30 min -> 3 h, extended by every real
# request (SEC-POLICY-13 deviation). See docs/decisions.md.
"""App settings, read from environment variables (or the repo-root .env file)."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    env: str = "dev"  # dev | test | prod

    database_url: str = "postgresql+psycopg://rentory:rentory@localhost:5432/rentory"
    test_database_url: str = "postgresql+psycopg://rentory:rentory@localhost:5432/rentory_test"
    storage_root: Path = Path(__file__).resolve().parents[2] / "storage"

    # Email: in dev everything goes to Mailpit (http://localhost:8025)
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    mail_from: str = "Rentory <no-reply@rentory.local>"
    frontend_url: str = "http://localhost:5173"

    # Sessions. Client QA (Nov 20) replaced SEC-POLICY-13's 30 min with a 3 h idle timeout that
    # slides: every real request resets it, background polling does not (see auth/deps.py).
    # The 12 h absolute cap is kept (covers a full counter shift); see docs/decisions.md.
    session_cookie_name: str = "rentory_session"
    session_idle_minutes: int = 180
    session_absolute_hours: int = 12
    cookie_secure: bool = False  # must be True in prod (HTTPS only)

    # New-device check (D7, AUTH-SESSION-08): a password login from a browser that isn't
    # remembered also needs a code sent by email. Set NEW_DEVICE_EMAIL_CHECK=false to skip it.
    new_device_email_check: bool = True

    # CSRF (SEC-POLICY-18): state-changing requests must carry the X-Rentory-CSRF header
    csrf_enforce: bool = True

    # TOTP (D3): Fernet key that encrypts authenticator secrets at rest (SEC-POLICY-16).
    # Make one with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Empty in prod = two-factor setup is switched off; dev and test fall back to a fixed key.
    totp_enc_key: str = ""

    @property
    def is_dev(self) -> bool:
        return self.env in ("dev", "test")


settings = Settings()
