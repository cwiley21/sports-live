"""Guarded PostgreSQL maintenance operations; safe before app configuration imports."""
import os
from pathlib import Path
import re
import secrets
import shlex
import time

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.pool import NullPool


TEST_DB_PREFIX = "nfl_live_test_"
# create_test_database names are nfl_live_test_<unix seconds>_<8 hex>; the creation time lets a
# later session's startup sweep tell a stale database from a concurrent run's.
_NAME_STAMP = re.compile(r"nfl_live_test_(\d{10})_[0-9a-f]{8}")
STALE_AFTER_SECONDS = 3600
ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
_HINT = "Start Postgres: docker compose up -d db, and set NFL_LIVE_TEST_ADMIN_URL (see docs/POSTGRES.md)"


class UnsafeDatabaseName(ValueError):
    """A requested target is not an explicitly disposable database."""


def assert_test_db_name(name: str) -> None:
    if not isinstance(name, str) or not re.fullmatch(r"nfl_live_test_[a-z0-9_]{1,40}", name):
        raise UnsafeDatabaseName("Only nfl_live_test_ names with 1-40 lowercase suffix characters are allowed")


def _read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        # Only parse values, never execute shell syntax or expand variables.
        lexer = shlex.shlex(value.strip(), posix=True)
        lexer.whitespace_split = True
        lexer.commenters = "#"
        try:
            values[key.strip()] = " ".join(lexer)
        except ValueError:
            raise RuntimeError("Malformed .env value; check quoting (see docs/POSTGRES.md)") from None
    return values


def admin_url() -> URL:
    local = _read_env(ENV_PATH)
    configured = os.environ.get("NFL_LIVE_TEST_ADMIN_URL") or local.get("NFL_LIVE_TEST_ADMIN_URL")
    try:
        if configured:
            url = make_url(configured)
        else:
            password = os.environ.get("POSTGRES_PASSWORD") or local.get("POSTGRES_PASSWORD")
            if not password:
                raise RuntimeError(_HINT)
            port = os.environ.get("NFL_LIVE_PG_PORT") or local.get("NFL_LIVE_PG_PORT") or "5432"
            url = URL.create("postgresql+psycopg2", username="nfl_live", password=password,
                             host="127.0.0.1", port=int(port), database="postgres")
        if url.get_backend_name() != "postgresql":
            raise RuntimeError("Test admin URL must use PostgreSQL; " + _HINT)
        live = os.environ.get("DATABASE_URL") or local.get("DATABASE_URL")
        live_database = make_url(live).database if live else None
        if live_database and (url.database == live_database or live_database == "postgres"):
            raise RuntimeError("Test admin URL must not name DATABASE_URL's database")
        return url.set(database="postgres")
    except (ArgumentError, ValueError, TypeError):
        # Do not include connection strings or passwords in error messages.
        raise RuntimeError("Invalid test admin configuration; " + _HINT) from None


def _admin_engine():
    # CREATE/DROP DATABASE cannot run within a transaction. NullPool closes each
    # maintenance connection instead of keeping a pool for a one-off operation.
    return create_engine(admin_url(), isolation_level="AUTOCOMMIT", poolclass=NullPool)


def create_test_database(suffix: str | None = None) -> str:
    name = TEST_DB_PREFIX + (
        f"{int(time.time())}_{secrets.token_hex(4)}" if suffix is None else suffix)
    assert_test_db_name(name)
    engine = _admin_engine()
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        engine.dispose()
    return name


def test_database_url(name: str) -> URL:
    assert_test_db_name(name)
    return admin_url().set(database=name)


def drop_test_database(name: str) -> None:
    assert_test_db_name(name)
    engine = _admin_engine()
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        engine.dispose()


def sweep_stale_test_databases(keep=(), *, now: float | None = None) -> None:
    """Remove stale disposable databases only; never a concurrent session's.

    A database is left alone when it is in ``keep``, has any open connection, or was created
    less than STALE_AFTER_SECONDS ago (a session creates its database a moment before it
    first connects). Names without a creation stamp (older format) are removed once idle.
    """
    keep = set(keep)
    now = time.time() if now is None else now
    engine = _admin_engine()
    try:
        with engine.connect() as conn:
            rows = list(conn.execute(text(
                "SELECT d.datname, EXISTS (SELECT 1 FROM pg_stat_activity a "
                "WHERE a.datname = d.datname) FROM pg_database d "
                "WHERE left(d.datname, :length) = :prefix"
            ), {"length": len(TEST_DB_PREFIX), "prefix": TEST_DB_PREFIX}))
    finally:
        engine.dispose()
    for name, in_use in rows:
        if name in keep or in_use:
            continue
        try:
            assert_test_db_name(name)
        except UnsafeDatabaseName:
            continue
        stamp = _NAME_STAMP.fullmatch(name)
        if stamp and now - int(stamp.group(1)) < STALE_AFTER_SECONDS:
            continue
        drop_test_database(name)
