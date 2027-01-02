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
RETENTION = ROOT / "scripts" / "retention-run.sh"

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


def test_seed_rejects_alternative_loopback_address() -> None:
    # 127.0.0.2 is loopback but NOT the Compose-published address — it could
    # silently select another local PostgreSQL server.
    result = run_bash(str(SEED), {**BASE_ENV, "POSTGRES_HOST": "127.0.0.2"})
    assert result.returncode == 1
    assert "exactly 127.0.0.1" in result.stderr


def test_seed_rejects_database_url_postgres_db_mismatch() -> None:
    result = run_bash(
        str(SEED),
        {**BASE_ENV, "DATABASE_URL": "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/otherdb"},
    )
    assert result.returncode == 1
    assert "POSTGRES_DB" in result.stderr
    assert "consistent" in result.stderr


def test_retention_rejects_database_url_postgres_db_mismatch_before_docker() -> None:
    # Same host and port, conflicting database names: the job must refuse
    # before Docker is started or any database is contacted.
    result = run_bash(
        str(RETENTION),
        {**BASE_ENV, "DATABASE_URL": "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/otherdb"},
    )
    assert result.returncode == 1
    assert "POSTGRES_DB" in result.stderr
    assert "consistent" in result.stderr
    assert "docker" not in result.stderr.lower()  # rejected before docker is invoked


def test_database_url_db_consistency_helper_matching_and_mismatching() -> None:
    # Hermetic check of the shared helper itself (no docker, no database):
    # matching names pass, a mismatch on the same host/port is rejected.
    matching = source_and(
        'DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5432/bookingsystem" '
        'POSTGRES_DB=bookingsystem require_database_url_db_consistency && echo consistent-ok'
    )
    assert matching.returncode == 0
    assert "consistent-ok" in matching.stdout

    mismatching = source_and(
        'DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5432/otherdb" '
        "POSTGRES_DB=bookingsystem require_database_url_db_consistency"
    )
    assert mismatching.returncode == 1
    assert "POSTGRES_DB" in mismatching.stderr
    assert "consistent" in mismatching.stderr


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


# --- genuinely valid dump truncated near the end of its data -----------------

def _pg_conn() -> dict | None:
    """Connection params for a disposable local postgres, from DATABASE_URL
    (set by CI to the postgres service) or the local Compose default."""
    import urllib.parse

    url = os.environ.get(
        "DATABASE_URL", "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/testdb"
    )
    u = urllib.parse.urlparse(url.replace("postgresql+psycopg://", "postgres://"))
    return {
        "host": u.hostname or "127.0.0.1",
        "port": str(u.port or 5432),
        "user": u.username or "postgres",
        "password": u.password or "postgres",
        "maintdb": (u.path or "/testdb").lstrip("/"),
    }


def _psql(conn: dict, sql: str, db: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "psql", "-h", conn["host"], "-p", conn["port"], "-U", conn["user"],
            "-d", db or conn["maintdb"], "-v", "ON_ERROR_STOP=1", "-tAc", sql,
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PGPASSWORD": conn["password"]},
        timeout=30,
    )


@pytest.mark.skipif(
    not (shutil.which("pg_dump") and shutil.which("pg_restore") and shutil.which("psql")),
    reason="needs pg_dump/pg_restore/psql",
)
def test_valid_dump_truncated_near_end_is_rejected_and_creates_no_target(tmp_path: Path) -> None:
    import uuid

    conn = _pg_conn()
    if _psql(conn, "SELECT 1").returncode != 0:
        pytest.skip("no reachable local postgres for creating a disposable dump")

    src = f"archive_src_{uuid.uuid4().hex[:8]}"
    target = f"archive_never_{uuid.uuid4().hex[:8]}"
    try:
        assert _psql(conn, f'CREATE DATABASE "{src}"', db="postgres").returncode == 0
        # enough rows that the compressed data tail is meaningful
        assert _psql(
            conn,
            "CREATE TABLE t AS SELECT g, md5(g::text) AS h FROM generate_series(1, 20000) g",
            db=src,
        ).returncode == 0
        dump = tmp_path / "valid.dump"
        r = subprocess.run(
            ["pg_dump", "-h", conn["host"], "-p", conn["port"], "-U", conn["user"],
             "-Fc", "-f", str(dump), src],
            capture_output=True, text=True,
            env={**os.environ, "PGPASSWORD": conn["password"]}, timeout=60,
        )
        assert r.returncode == 0, r.stderr
        assert dump.stat().st_size > 1024

        # sanity: the untouched dump IS valid
        assert source_and(f'archive_is_valid "{dump}" && echo valid || echo invalid').stdout.strip() == "valid"

        # truncate the final 128 bytes of the data section
        trunc = tmp_path / "truncated.dump"
        data = dump.read_bytes()
        trunc.write_bytes(data[:-128])

        # pg_restore --list alone would still pass; the full read must fail
        listing_only = subprocess.run(
            ["pg_restore", "--list", str(trunc)], capture_output=True, text=True,
            env={**os.environ, "PGPASSWORD": conn["password"]}, timeout=30,
        )
        full_read = subprocess.run(
            ["pg_restore", "--file=/dev/null", str(trunc)], capture_output=True, text=True,
            env={**os.environ, "PGPASSWORD": conn["password"]}, timeout=30,
        )
        assert full_read.returncode != 0  # the truncation is real

        # archive_is_valid must reject it
        assert source_and(f'archive_is_valid "{trunc}" && echo valid || echo invalid').stdout.strip() == "invalid"

        # db-restore must abort and create no target database
        before = _psql(conn, "SELECT count(*) FROM pg_database", db="postgres").stdout.strip()
        result = run_bash(
            str(DB_RESTORE), BASE_ENV,
            args=[str(trunc), "--target-db", target,
                  "--host", conn["host"], "--port", conn["port"]],
        )
        assert result.returncode == 1
        assert "Aborting BEFORE creating any database" in result.stderr
        after = _psql(conn, "SELECT count(*) FROM pg_database", db="postgres").stdout.strip()
        assert before == after
        exists = _psql(conn, f"SELECT 1 FROM pg_database WHERE datname = '{target}'", db="postgres")
        assert exists.stdout.strip() == ""
    finally:
        _psql(conn, f'DROP DATABASE IF EXISTS "{src}"', db="postgres")
        _psql(conn, f'DROP DATABASE IF EXISTS "{target}"', db="postgres")
