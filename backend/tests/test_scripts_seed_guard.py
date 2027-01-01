"""Seed-safeguard tests for scripts/db-seed.sh (ticket 14).

The local seed wrapper must REJECT unsafe targets using dummy values, before
contacting any database or Docker: production environments, non-loopback hosts,
and a missing SEED_ADMIN_PASSWORD. These tests therefore run without Docker
and without any database — the guard fires first.

Also covers credential URL-encoding in scripts/db-common.sh (passwords with
@ / : / must not corrupt the psycopg URL).
"""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "scripts" / "db-seed.sh"
COMMON = ROOT / "scripts" / "db-common.sh"


# Point the scripts at a nonexistent env file so a developer's local .env can
# never leak values (e.g. SEED_ADMIN_PASSWORD) into these guard tests.
HERMETIC_ENV_FILE = "/nonexistent-bookingsystem-test.env"


def run_seed(extra_env: dict, remove: tuple[str, ...] = ()) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["BOOKINGSYSTEM_ENV_FILE"] = HERMETIC_ENV_FILE
    env.update(extra_env)
    for key in remove:
        env.pop(key, None)
    return subprocess.run(
        ["bash", str(SEED)],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        cwd=ROOT,
    )


BASE_ENV = {
    "ENVIRONMENT": "development",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "5432",
    "SEED_ADMIN_PASSWORD": "dummy-password-for-guard-test",
}


def test_seed_rejects_production_environment() -> None:
    result = run_seed({**BASE_ENV, "ENVIRONMENT": "production"})
    assert result.returncode == 1
    assert "production" in result.stderr.lower()
    # rejected before any docker/database contact
    assert "docker" not in result.stderr.lower()


def test_seed_rejects_non_loopback_host() -> None:
    result = run_seed({**BASE_ENV, "POSTGRES_HOST": "prod-db.example.com"})
    assert result.returncode == 1
    assert "loopback" in result.stderr.lower()
    assert "prod-db.example.com" in result.stderr


def test_seed_rejects_missing_admin_password() -> None:
    result = run_seed(BASE_ENV, remove=("SEED_ADMIN_PASSWORD",))
    assert result.returncode == 1
    assert "SEED_ADMIN_PASSWORD" in result.stderr


def test_seed_rejects_maintenance_database() -> None:
    for db in ("postgres", "template0", "template1"):
        result = run_seed({**BASE_ENV, "POSTGRES_DB": db})
        assert result.returncode == 1, db
        assert "not an expected local application database" in result.stderr


def test_seed_rejects_empty_admin_password() -> None:
    result = run_seed({**BASE_ENV, "SEED_ADMIN_PASSWORD": ""})
    assert result.returncode == 1
    assert "SEED_ADMIN_PASSWORD" in result.stderr


def test_compose_db_url_encodes_special_characters_in_credentials() -> None:
    env = dict(os.environ)
    env["BOOKINGSYSTEM_ENV_FILE"] = HERMETIC_ENV_FILE
    env.update(
        {
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": "5432",
            "POSTGRES_USER": "rest@urant",
            "POSTGRES_PASSWORD": "p@ss:w/rd#1",
            "POSTGRES_DB": "bookingsystem",
        }
    )
    result = subprocess.run(
        ["bash", "-c", f'source "{COMMON}"; compose_db_url'],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0
    url = result.stdout.strip()
    assert url == (
        "postgresql+psycopg://rest%40urant:p%40ss%3Aw%2Frd%231@127.0.0.1:5432/bookingsystem"
    )


def test_is_loopback_host_accepts_only_local_addresses() -> None:
    env = dict(os.environ)
    env["BOOKINGSYSTEM_ENV_FILE"] = HERMETIC_ENV_FILE
    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{COMMON}"; for h in 127.0.0.1 127.0.0.9 localhost ::1 db internal.example.com 10.0.0.5; do '
            "if is_loopback_host \"$h\"; then echo \"$h yes\"; else echo \"$h no\"; fi; done",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0
    out = dict(line.split() for line in result.stdout.strip().splitlines())
    assert out["127.0.0.1"] == "yes"
    assert out["localhost"] == "yes"
    assert out["::1"] == "yes"
    assert out["db"] == "no"
    assert out["internal.example.com"] == "no"
    assert out["10.0.0.5"] == "no"
