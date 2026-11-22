"""One migrated database per pytest process; guarded, commit-aware cleanup."""
import os
import re
from time import perf_counter

from sqlalchemy import event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import sessionmaker

from src.core.db_engine import create_db_engine
from tests._pgadmin import assert_test_db_name

_engine = None
_dirty = False
_tracking_installed = False
_cleaning = False
_dirty_tables = set()
_truncate_tables = None
truncate_count = 0
truncate_seconds = 0.0


def test_db_name() -> str:
    return make_url(os.environ["DATABASE_URL"]).database


def pg_engine() -> Engine:
    global _engine
    if _engine is None:
        assert_test_db_name(test_db_name())
        _engine = create_db_engine(os.environ["DATABASE_URL"])
    return _engine


def file_engine(tmp_path) -> Engine:
    """Compatibility signature; the session database replaces the old file."""
    return pg_engine()


def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def two_connections(tmp_path):
    """Independent sessions and connections sharing committed data."""
    factory = session_factory(file_engine(tmp_path))
    return factory(), factory()


def mark_dirty() -> None:
    """Call after writes through AUTOCOMMIT connections (no commit event)."""
    global _dirty
    _dirty = True
    # An explicit dirty mark has no statement metadata: clean all tables.
    _dirty_tables.add(None)


def consume_dirty() -> bool:
    global _dirty, _truncate_tables
    previous, _dirty = _dirty, False
    _truncate_tables = set(_dirty_tables) if previous else None
    _dirty_tables.clear()
    return previous


def _on_commit(connection):
    global _dirty
    writes = connection.info.pop("pg_test_writes", set())
    if not _cleaning and connection.engine.url.database == test_db_name() and writes:
        _dirty = True
        _dirty_tables.update(writes)


def _on_rollback(connection):
    connection.info.pop("pg_test_writes", None)


_WRITE_TARGET = re.compile(
    r'^\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?:"?public"?\.)?"?([a-z_][a-z0-9_]*)"?',
    re.IGNORECASE,
)


def _before_cursor_execute(connection, cursor, statement, parameters, context, executemany):
    if _cleaning or connection.engine.url.database != test_db_name():
        return
    match = _WRITE_TARGET.match(statement)
    if match:
        target = match.group(1)
    elif re.search(r'\b(INSERT|UPDATE|DELETE|TRUNCATE|ALTER|CREATE|DROP)\b', statement, re.IGNORECASE):
        # CTE writes and unfamiliar SQL fall back to the full application set.
        target = None
    else:
        return
    connection.info.setdefault("pg_test_writes", set()).add(target)
    if connection.get_execution_options().get("isolation_level") == "AUTOCOMMIT":
        mark_dirty()


def install_dirty_tracking() -> None:
    global _tracking_installed
    if not _tracking_installed:
        event.listen(Engine, "commit", _on_commit)
        event.listen(Engine, "rollback", _on_rollback)
        event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
        _tracking_installed = True


def truncate_all(engine: Engine) -> None:
    """Clear application rows only, never the migration revision."""
    global _cleaning, truncate_count, truncate_seconds, _truncate_tables
    assert_test_db_name(engine.url.database)
    from src.models import Base
    import src.nba_analytics.models  # noqa: F401  (Phase 14 tables must be truncated too)

    started = perf_counter()
    _cleaning = True
    try:
        with engine.begin() as connection:
            # Leaked read sessions can hold AccessShare locks. TRUNCATE needs
            # exclusive locks, so terminate idle transactions in this test DB.
            connection.execute(text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname=current_database() AND pid <> pg_backend_pid() "
                "AND state='idle in transaction'"
            ))
            quote = engine.dialect.identifier_preparer.quote
            names = {table.name for table in Base.metadata.sorted_tables}
            # Measured full-schema cleanup exceeded 25ms. Restrict to committed
            # write targets; CASCADE includes their FK dependants. Unknown SQL
            # and explicit AUTOCOMMIT dirty marks conservatively clean all.
            targets = _truncate_tables
            if targets and None not in targets and targets <= names:
                names = targets
            tables = ", ".join(quote(name) for name in sorted(names))
            # TRUNCATE skips row-level DELETE triggers (analytics is append-only)
            # and restarts identities without recreating any schema objects.
            connection.exec_driver_sql(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE")
    finally:
        _cleaning = False
        _truncate_tables = None
    truncate_count += 1
    truncate_seconds += perf_counter() - started
