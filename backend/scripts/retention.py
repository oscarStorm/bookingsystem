"""Standalone retention / anonymization job (ticket 09, ADR-0009).

Run from backend/:  python -m scripts.retention

Uses DATABASE_URL (and SECRET_KEY) from the environment, exactly like the app —
locally via the gitignored .env, in production via the Render dashboard. Intended
to run on a schedule: a cron job locally, a Render scheduled job in production
(e.g. nightly). Idempotent: already-anonymized reservations are skipped, so
re-running is always safe.
"""

from app.config.settings import get_settings
from app.database.session import get_session_factory
from app.services.retention import run_retention


def main() -> None:
    get_settings()  # fail fast when DATABASE_URL / SECRET_KEY are missing
    session = get_session_factory()()
    try:
        report = run_retention(session)
        print(
            f"Retention OK: anonymized {report.anonymized_reservations} reservation(s), "
            f"deleted {report.deleted_customers} customer row(s), "
            f"deleted {report.deleted_expired_notes} expired table note(s) "
            f"(cutoff {report.cutoff.isoformat()})."
        )
    finally:
        session.close()


if __name__ == "__main__":
    main()
