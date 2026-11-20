"""App settings, read from environment variables (or the repo-root .env file)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    env: str = "dev"  # dev | test | prod

    database_url: str = "postgresql+psycopg://rentory:rentory@localhost:5432/rentory"
    test_database_url: str = "postgresql+psycopg://rentory:rentory@localhost:5432/rentory_test"

    # Email: in dev everything goes to Mailpit (http://localhost:8025)
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    mail_from: str = "Rentory <no-reply@rentory.local>"
    frontend_url: str = "http://localhost:5173"

    # Sessions (SEC-POLICY-13): 30 min idle OR 12 h absolute, whichever comes first
    session_cookie_name: str = "rentory_session"
    session_idle_minutes: int = 30
    session_absolute_hours: int = 12
    cookie_secure: bool = False  # must be True in prod (HTTPS only)

    # CSRF (SEC-POLICY-18): state-changing requests must carry the X-Rentory-CSRF header
    csrf_enforce: bool = True

    @property
    def is_dev(self) -> bool:
        return self.env in ("dev", "test")


settings = Settings()
