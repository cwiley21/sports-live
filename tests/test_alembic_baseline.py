"""Exercise the frozen migration on real, guarded disposable PostgreSQL DBs."""
from contextlib import contextmanager

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.pool import NullPool

from src.core.migrations import (
    SchemaNotAtHead, alembic_config, assert_schema_at_head, head_revision,
    upgrade_to_head,
)
from src.models import Base
from tests import _pgadmin as pg


# No false-positive differences observed; each future exception must name and
# document one precise reflected Float/DOUBLE PRECISION difference here.
ALLOWED_DIFFS = []


@contextmanager
def scratch_database(*, migrate=True):
    name = pg.create_test_database()
    url = pg.test_database_url(name)
    engine = create_engine(url, poolclass=NullPool)
    try:
        if migrate:
            upgrade_to_head(url)
        yield engine
    finally:
        engine.dispose()
        pg.drop_test_database(name)


@pytest.fixture(scope="module")
def baseline_engine():
    with scratch_database() as engine:
        yield engine


@pytest.fixture
def conn(baseline_engine):
    # Roll back writes so tests do not depend on execution order. This module
    # owns its DB; it does not share the later session fixture's database.
    with baseline_engine.connect() as connection:
        transaction = connection.begin()
        try:
            yield connection
        finally:
            transaction.rollback()


def public_tables(connection):
    return set(connection.execute(text(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE' "
        "AND table_name <> 'alembic_version'"
    )).scalars())


def test_all_model_tables_exist(conn):
    """An empty DB gains every model table, with no extra application tables."""
    assert public_tables(conn) == set(Base.metadata.tables)


def test_no_drift(conn):
    """Every migrated column, type, default, index and FK agrees with metadata."""
    migration = MigrationContext.configure(conn, opts={
        "compare_type": True, "compare_server_default": True,
    })
    assert compare_metadata(migration, Base.metadata) == ALLOWED_DIFFS


def test_partial_indexes_have_where(conn):
    """Postgres must receive predicates instead of full unique indexes."""
    indexes = dict(conn.execute(text(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname='public' "
        "AND indexname IN ('uq_provider_jobs_active','uq_provider_player_target')"
    )).all())
    assert 'WHERE' in indexes['uq_provider_jobs_active']
    assert "'failed'" in indexes['uq_provider_jobs_active']
    assert 'WHERE' in indexes['uq_provider_player_target']
    assert 'internal_key IS NOT NULL' in indexes['uq_provider_player_target']


def test_job_dedupe_reenqueue_after_success(conn):
    """Active jobs deduplicate; a succeeded partition can be enqueued again."""
    insert = text(
        "INSERT INTO provider_jobs "
        "(provider,job_type,partition_key,status,attempts,max_attempts,run_after) "
        "VALUES ('baseline','import','same-key','queued',0,3,CURRENT_TIMESTAMP) "
        "RETURNING id"
    )
    first = conn.scalar(insert)
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(insert)
    conn.execute(text("UPDATE provider_jobs SET status='succeeded' WHERE id=:id"), {"id": first})
    assert conn.scalar(insert) != first


def test_analytics_append_only(conn):
    """Both UPDATE and DELETE are rejected by the stable row-level triggers."""
    row_id = conn.scalar(text(
        "INSERT INTO analytics_values (fetched_at,available_at) "
        "VALUES (CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) RETURNING id"
    ))
    for statement in (
        "UPDATE analytics_values SET value_num=2 WHERE id=:id",
        "DELETE FROM analytics_values WHERE id=:id",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            with conn.begin_nested():
                conn.execute(text(statement), {"id": row_id})
    triggers = set(conn.execute(text(
        "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE NOT t.tgisinternal AND n.nspname='public' AND c.relname='analytics_values'"
    )).scalars())
    assert triggers == {'trg_analytics_values_no_update', 'trg_analytics_values_no_delete'}


def test_constraint_names_follow_convention(conn):
    """Migrations retain deterministic names rather than PostgreSQL defaults."""
    names = set(conn.execute(text(
        "SELECT c.conname FROM pg_constraint c "
        "JOIN pg_namespace n ON n.oid=c.connamespace "
        "JOIN pg_class t ON t.oid=c.conrelid "
        "WHERE n.nspname='public' AND t.relname <> 'alembic_version'"
    )).scalars())
    # Exact metadata comparison preserves existing explicit names, notably
    # uq_provider_link_key, whose legitimate suffix resembles a PG auto-name.
    # The dialect applies deterministic truncation to names over 63 characters.
    preparer = conn.dialect.identifier_preparer
    expected = {
        preparer.format_constraint(constraint)
        for table in Base.metadata.tables.values() for constraint in table.constraints
    }
    assert names == expected


def test_baseline_revision_is_stable():
    """Later revisions have a stable baseline id to reference as their parent."""
    directory = ScriptDirectory.from_config(alembic_config())
    # The head moves as phases add revisions; the baseline must stay the root of the chain.
    assert directory.get_base() == "0001_baseline"
    assert directory.get_revision("0001_baseline").down_revision is None
    assert "0001_baseline" in {r.revision for r in directory.walk_revisions()}
    assert head_revision() == directory.get_current_head()


def test_downgrade_upgrade_roundtrip():
    """The explicit downgrade removes dependent objects and can be reapplied."""
    with scratch_database() as engine:
        cfg = alembic_config(engine.url)
        command.downgrade(cfg, "base")
        with engine.connect() as connection:
            assert public_tables(connection) == set()
        upgrade_to_head(engine.url)
        assert_schema_at_head(engine)
        with engine.connect() as connection:
            assert public_tables(connection) == set(Base.metadata.tables)


def test_guard_refuses_empty_database():
    """Startup refuses an empty database and supplies the recovery command."""
    with scratch_database(migrate=False) as engine:
        with pytest.raises(SchemaNotAtHead, match="alembic upgrade head"):
            assert_schema_at_head(engine)


def test_guard_refuses_behind_database():
    """An existing version table cannot hide an outdated schema version."""
    with scratch_database(migrate=False) as engine:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            connection.execute(text("INSERT INTO alembic_version VALUES ('obsolete_revision')"))
        with pytest.raises(SchemaNotAtHead, match="obsolete_revision"):
            assert_schema_at_head(engine)


def test_guard_passes_at_head(baseline_engine):
    """An explicitly migrated database is allowed to start the app."""
    assert_schema_at_head(baseline_engine)


def test_integer_id_sequences_exist(conn):
    """The later copy tool can discover each generated integer-id sequence."""
    for table in Base.metadata.tables.values():
        column = table.c.get('id')
        if column is not None and column.primary_key and column.type.python_type is int:
            assert conn.scalar(text("SELECT pg_get_serial_sequence(:table,'id')"), {"table": table.name})


def test_config_keeps_percent_password_outside_ini():
    """Percent characters in credentials must bypass ini interpolation."""
    url = "postgresql+psycopg2://example:percent%25@localhost/scratch"
    cfg = alembic_config(url)
    assert cfg.attributes['url'] == url
    assert cfg.get_main_option('sqlalchemy.url') is None


def test_migrations_refuse_sqlite():
    """The legacy live SQLite database cannot accidentally receive Alembic DDL."""
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        upgrade_to_head("sqlite://")


def test_application_init_guard_checks_selected_engine(monkeypatch, pg_db_engine):
    from src.core import database
    monkeypatch.setattr(database, "engine", pg_db_engine)
    database.init_db()
    with scratch_database(migrate=False) as engine:
        monkeypatch.setattr(database, "engine", engine)
        with pytest.raises(SchemaNotAtHead, match="alembic upgrade head"):
            database.init_db()
        with engine.connect() as connection:
            assert public_tables(connection) == set()


@pytest.mark.parametrize("kind", ["admin", "backfill", "rosters"])
def test_cli_refuses_unmigrated_database(kind, capsys):
    from src.admin import cli
    from src.ingest import backfill, rosters
    commands = {
        "admin": (cli.main, ["list-admins"]),
        "backfill": (backfill.main, ["--sport", "nba"]),
        "rosters": (rosters.main, ["--sport", "nba", "--no-bios"]),
    }
    with scratch_database(migrate=False) as engine:
        entry, args = commands[kind]
        # Run outside a rewritten assert: never render the credential-bearing URL.
        result = entry(["--db-url", engine.url.render_as_string(hide_password=False), *args])
        assert result == 2
        assert "alembic upgrade head" in capsys.readouterr().err
        with engine.connect() as connection:
            assert public_tables(connection) == set()


def test_migration_engine_bounds_lock_wait(monkeypatch):
    """env.py must not let DDL queue forever behind a long transaction (WR-07)."""
    import sqlalchemy

    seen = []
    real = sqlalchemy.create_engine

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(sqlalchemy, "create_engine", spy)
    with scratch_database(migrate=False) as engine:
        upgrade_to_head(engine.url)
    assert seen and "lock_timeout=10000" in seen[0]["connect_args"]["options"]
