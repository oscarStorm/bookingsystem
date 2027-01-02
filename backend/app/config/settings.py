"""Environment-based configuration.

All values come from the process environment; locally they are provided by a
gitignored `.env` file (see `.env.example` at the repo root). Secrets
(DATABASE_URL, SECRET_KEY, RESEND_API_KEY, SEED_ADMIN_PASSWORD) must never be
hardcoded or committed — required values fail fast when missing.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # `.env` next to the backend working directory, or one level up at the
        # repo root — both are gitignored.
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Literal["development", "test", "production"] = "development"

    # PostgreSQL connection string (Neon Frankfurt in prod, sslmode=require)
    database_url: str

    # Secret used to sign the staff session cookie
    secret_key: str

    # Resend API key for the single confirmation email (optional in dev;
    # without it, emails are skipped and reservations still succeed)
    resend_api_key: str | None = None

    # Sender address for the confirmation email (Resend-verified domain in prod)
    resend_from_email: str = "Restaurant <onboarding@resend.dev>"

    # Public base URL used to build the cancellation link in emails
    # (e.g. https://bookingsystem.onrender.com). Defaults to the request's base URL.
    public_base_url: str | None = None

    # Password for the seeded admin staff account (consumed by the seed script)
    seed_admin_password: str | None = None

    # Public venue contact details shown in the customer SPA (ticket 10),
    # served via GET /api/venue. Optional; unset fields are hidden by the SPA.
    venue_address: str | None = None
    venue_phone: str | None = None
    venue_email: str | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
