"""Safeguard regression tests for the ticket-14 scripts (review round 2).

Covers:
- strict loopback validation (127.example.org must NOT count as loopback)
- db-start.sh / db-seed.sh refusing non-loopback POSTGRES_HOST before any contact
- archive verification: invalid and truncated custom-format dumps must be
  rejected, and db-restore.sh must abort BEFORE creating any database

All tests use dummy values and never contact an external database. The archive
tests need either a local `pg_restore` binary or Docker (whichever is available);
they are skipped when neither exists.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMMON = ROOT / "scripts" / "db-common.sh"
SEED = ROOT / "scripts" / "db-seed.sh"
DB_START = ROOT / "scripts" / "db-start.sh"
DB_RESTORE = ROOT / "scripts" / "db-restore.sh"

HERMETIC_ENV_FILE = "/nonexistent-bookingsystem-test.env"


def run_bash(script: str, extra_env: dict | None = None, args: list[str] | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["BOOKINGSYSTEM_ENV_FILE"] = HERMETIC_ENV_FILE
    env.update(extra_env or {})
    return subprocess.run(
        ["bash", script, *(args or [])],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        cwd=ROOT,
    )


def source_and(cmd: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "BOOKINGSYSTEM_ENV_FILE": HERMETIC_ENV_FILE, **(extra_env or {})}
    return subprocess.run(
        ["bash", "-c", f'source "{COMMON}"; {cmd}'],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


# --- strict loopback validation ---------------------------------------------

@pytest.mark.parametrize(
    "host,expected",
    [
        ("127.0.0.1", True),
        ("127.1.2.3", True),      # whole 127.0.0.0/8 is loopback
        ("127.255.255.254", True),
        ("localhost", True),
        ("::1", True),
        ("127.example.org", False),   # hostname under 127.* is NOT loopback
        ("127.0.0.1.evil.com", False),
        ("999.1.1.1", False),         # not even valid IPv4, and not 127/8
        ("10.0.0.5", False),
        ("db", False),
        ("db.internal.example.com", False),
        ("203.0.113.10", False),
        ("", False),
    ],
)
def test_is_loopback_host_strict(host: str, expected: bool) -> None:
    result = source_and(
        f'if is_loopback_host "{host}"; then echo yes; else echo no; fi'
    )
    assert result.returncode == 0
    assert result.stdout.strip() == ("yes" if expected else "no")


# --- host guards fire before any contact -------------------------------------

BASE_ENV = {
    "ENVIRONMENT": "development",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "5432",
    "SEED_ADMIN_PASSWORD": "dummy-password-for-guard-test",
}


def test_seed_rejects_lookalike_loopback_hostname() -> None:
    result = run_bash(
        str(SEED),
        {**BASE_ENV, "POSTGRES_HOST": "127.example.org"},
    )
    assert result.returncode == 1
    assert "strict loopback" in result.stderr


def test_db_start_rejects_remote_host_before_docker() -> None:
    result = run_bash(str(DB_START), {**BASE_ENV, "POSTGRES_HOST": "203.0.113.10"})
    assert result.returncode == 1
    assert "strict loopback" in result.stderr
    assert "docker" not in result.stderr.lower()  # rejected before docker is invoked


# --- archive verification -----------------------------------------------------

has_pg_tools = shutil.which("pg_restore") is not None or shutil.which("docker") is not None


@pytest.mark.skipif(not has_pg_tools, reason="needs pg_restore or docker")
def test_archive_is_valid_rejects_garbage(tmp_path: Path) -> None:
    bad = tmp_path / "bad.dump"
    bad.write_text("this is definitely not a pg_dump archive\n")
    result = source_and(f'archive_is_valid "{bad}" && echo valid || echo invalid')
    assert result.stdout.strip() == "invalid"


@pytest.mark.skipif(not has_pg_tools, reason="needs pg_restore or docker")
def test_archive_is_valid_rejects_truncated_archive(tmp_path: Path) -> None:
    # custom-format archives start with the PGDMP magic; a truncated header
    # must be rejected by pg_restore --list
    trunc = tmp_path / "truncated.dump"
    trunc.write_bytes(b"PGDMP\x00\x01\x02")
    result = source_and(f'archive_is_valid "{trunc}" && echo valid || echo invalid')
    assert result.stdout.strip() == "invalid"


@pytest.mark.skipif(not has_pg_tools, reason="needs pg_restore or docker")
def test_db_restore_aborts_before_creating_database_on_invalid_archive(tmp_path: Path) -> None:
    bad = tmp_path / "bad.dump"
    bad.write_text("not a dump\n")
    result = run_bash(
        str(DB_RESTORE),
        BASE_ENV,
        args=[str(bad), "--target-db", "should_never_be_created", "--host", "127.0.0.1", "--port", "5432"],
    )
    assert result.returncode == 1
    assert "Aborting BEFORE creating any database" in result.stderr
