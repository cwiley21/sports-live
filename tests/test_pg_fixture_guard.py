"""Name and credential guards plus one real PostgreSQL lifecycle check."""
import time

import pytest
from sqlalchemy import text

from tests import _pgadmin as pg


@pytest.mark.parametrize("name", ["nfl_live", "postgres", "", 'nfl_live_test_x"; DROP DATABASE nfl_live; --',
                                  "NFL_LIVE_TEST_x", "nfl_live_test_", "nfl_live_test_" + "a" * 41,
                                  "nfl_live_test_abc\n"])
def test_reject_unsafe_name(name):
    with pytest.raises(pg.UnsafeDatabaseName):
        pg.assert_test_db_name(name)


def test_accept_disposable_name():
    pg.assert_test_db_name("nfl_live_test_abc123")


def test_drop_guard_runs_before_connection(monkeypatch):
    monkeypatch.setattr(pg, "create_engine", lambda *a, **k: pytest.fail("must not connect"))
    with pytest.raises(pg.UnsafeDatabaseName):
        pg.drop_test_database("nfl_live")


def test_create_guard_runs_before_connection(monkeypatch):
    monkeypatch.setattr(pg, "create_engine", lambda *a, **k: pytest.fail("must not connect"))
    with pytest.raises(pg.UnsafeDatabaseName):
        pg.create_test_database('bad";')


def test_env_parser(tmp_path):
    path = tmp_path / ".env"
    assert pg._read_env(path) == {}
    path.write_text('# comment\n A = "hello # world" # trailing\nB=\'quoted\'\nC=value # comment\nEMPTY=\n', encoding="utf-8")
    assert pg._read_env(path) == {"A": "hello # world", "B": "quoted", "C": "value", "EMPTY": ""}


@pytest.fixture
def config(monkeypatch, tmp_path):
    monkeypatch.setattr(pg, "ENV_PATH", tmp_path / ".env")
    for key in ("NFL_LIVE_TEST_ADMIN_URL", "POSTGRES_PASSWORD", "NFL_LIVE_PG_PORT", "DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def test_admin_refuses_live_database(config):
    config.setenv("NFL_LIVE_TEST_ADMIN_URL", "postgresql+psycopg2://u:p@localhost/nfl_live")
    config.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@localhost/nfl_live")
    with pytest.raises(RuntimeError, match="must not name"):
        pg.admin_url()


def test_admin_forces_maintenance_database(config):
    config.setenv("NFL_LIVE_TEST_ADMIN_URL", "postgresql+psycopg2://u:p@localhost/scratch")
    assert pg.admin_url().database == "postgres"


def test_admin_refuses_live_maintenance_database(config):
    config.setenv("NFL_LIVE_TEST_ADMIN_URL", "postgresql+psycopg2://u:p@localhost/scratch")
    config.setenv("DATABASE_URL", "postgresql+psycopg2://u:p@localhost/postgres")
    with pytest.raises(RuntimeError, match="must not name"):
        pg.admin_url()


def test_admin_sources_and_escaped_password(config):
    pg.ENV_PATH.write_text('POSTGRES_PASSWORD="file#password"\nNFL_LIVE_PG_PORT=5544\n', encoding="utf-8")
    assert pg.admin_url().password == "file#password"
    assert pg.admin_url().port == 5544
    config.setenv("POSTGRES_PASSWORD", "env@password")
    assert pg.admin_url().password == "env@password"
    config.setenv("NFL_LIVE_TEST_ADMIN_URL", "postgresql+psycopg2://u:explicit@localhost/postgres")
    assert pg.admin_url().password == "explicit"


def test_admin_missing_configuration(config):
    with pytest.raises(RuntimeError, match="Start Postgres"):
        pg.admin_url()


def test_admin_refuses_non_postgres(config):
    config.setenv("NFL_LIVE_TEST_ADMIN_URL", "sqlite:///scratch")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        pg.admin_url()


def test_admin_invalid_url_does_not_echo_secret(config):
    config.setenv("NFL_LIVE_TEST_ADMIN_URL", "not-a-url-secret")
    with pytest.raises(RuntimeError, match="Invalid test admin configuration") as error:
        pg.admin_url()
    assert "not-a-url-secret" not in str(error.value)


def test_admin_explicit_file_url_and_environment_precedence(config):
    pg.ENV_PATH.write_text('NFL_LIVE_TEST_ADMIN_URL="postgresql+psycopg2://u:file@localhost/postgres"\n', encoding="utf-8")
    assert pg.admin_url().password == "file"
    config.setenv("NFL_LIVE_TEST_ADMIN_URL", "postgresql+psycopg2://u:environment@localhost/postgres")
    assert pg.admin_url().password == "environment"


NOW = 1_800_000_000
OLD = f"nfl_live_test_{NOW - 2 * pg.STALE_AFTER_SECONDS}_0123abcd"
YOUNG = f"nfl_live_test_{NOW - 60}_0123abcd"


def _sweep(monkeypatch, rows, keep=()):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, statement, parameters):
            return rows

    class Engine:
        def connect(self):
            return Connection()

        def dispose(self):
            pass

    dropped = []
    monkeypatch.setattr(pg, "_admin_engine", lambda: Engine())
    monkeypatch.setattr(pg, "drop_test_database", dropped.append)
    pg.sweep_stale_test_databases(keep=keep, now=NOW)
    return dropped


def test_sweep_spares_concurrent_sessions(monkeypatch):
    """A second pytest run must not drop the first run's database (WR-08)."""
    rows = [(OLD, False), (YOUNG, False), (OLD.replace("0123", "4567"), True),
            ("nfl_live_test_legacyhex12", True), ("nfl_live_test_legacyhex13", False)]
    assert _sweep(monkeypatch, rows) == [OLD, "nfl_live_test_legacyhex13"]


def test_created_names_carry_a_creation_stamp(monkeypatch):
    class Engine:
        def connect(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def exec_driver_sql(self, sql):
            pass

        def dispose(self):
            pass

    monkeypatch.setattr(pg, "_admin_engine", lambda: Engine())
    name = pg.create_test_database()
    pg.assert_test_db_name(name)
    stamp = pg._NAME_STAMP.fullmatch(name)
    assert stamp and abs(int(stamp.group(1)) - time.time()) < 60


def test_sweep_preserves_active_and_unsafe_names(monkeypatch):
    class Result:
        def __iter__(self):
            return iter([("nfl_live", False), ("postgres", False), ("nfl_live_test_active", False),
                         ("nfl_live_test_stale", False), ('nfl_live_test_bad"', False)])

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, statement, parameters):
            assert parameters["prefix"] == pg.TEST_DB_PREFIX
            return Result()

    class Engine:
        disposed = False

        def connect(self):
            return Connection()

        def dispose(self):
            self.disposed = True

    engine = Engine()
    dropped = []
    monkeypatch.setattr(pg, "_admin_engine", lambda: engine)
    monkeypatch.setattr(pg, "drop_test_database", dropped.append)
    pg.sweep_stale_test_databases(keep=["nfl_live_test_active"])
    assert dropped == ["nfl_live_test_stale"]
    assert engine.disposed


def test_database_round_trip():
    name = pg.create_test_database()
    engine = pg._admin_engine()
    try:
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM pg_database WHERE datname=:name"), {"name": name}) == 1
        pg.drop_test_database(name)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM pg_database WHERE datname=:name"), {"name": name}) == 0
    finally:
        engine.dispose()
        pg.drop_test_database(name)


def test_session_database_migrated_and_utc(pg_db_engine):
    from src.core.migrations import head_revision
    pg.assert_test_db_name(pg_db_engine.url.database)
    with pg_db_engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == head_revision()
        assert conn.scalar(text("SHOW timezone")) == "UTC"
        assert conn.scalar(text("SHOW application_name")) == "nfl-live"
        assert conn.scalar(text("SHOW lock_timeout")) == "10s"
        assert conn.scalar(text("SHOW idle_in_transaction_session_timeout")) == "1min"


def test_truncate_clears_committed_rows_and_append_only_values(pg_db_engine):
    from tests import _pgdb
    with pg_db_engine.begin() as conn:
        conn.execute(text("INSERT INTO analytics_values (fetched_at,available_at) "
                          "VALUES (CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
    assert _pgdb.consume_dirty()
    _pgdb.truncate_all(pg_db_engine)
    assert not _pgdb.consume_dirty(), "cleanup must not mark itself dirty"
    with pg_db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM analytics_values")) == 0
        assert conn.scalar(text("SELECT version_num FROM alembic_version"))
    with pg_db_engine.begin() as conn:
        row_id = conn.scalar(text("INSERT INTO analytics_values (fetched_at,available_at) "
                                  "VALUES (CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) RETURNING id"))
        assert row_id == 1


def test_truncate_refuses_live_database_before_connecting():
    from types import SimpleNamespace
    from tests._pgdb import truncate_all
    engine = SimpleNamespace(url=SimpleNamespace(database="nfl_live"))
    with pytest.raises(pg.UnsafeDatabaseName):
        truncate_all(engine)


def test_postgres_engine_refuses_sqlite():
    from src.core.db_engine import create_db_engine
    with pytest.raises(ValueError, match="SQLite is no longer supported"):
        create_db_engine("sqlite://")


def test_compatibility_helpers_use_shared_engine(tmp_path, pg_db_engine):
    from tests._pgdb import file_engine, two_connections
    assert file_engine(tmp_path) is pg_db_engine
    one, two = two_connections(tmp_path)
    try:
        assert one.bind is pg_db_engine and two.bind is pg_db_engine
        assert one.connection().connection is not two.connection().connection
    finally:
        one.close()
        two.close()


def test_dirty_tracking_ignores_reads_and_rolled_back_writes(pg_db_engine):
    from tests import _pgdb
    _pgdb.consume_dirty()
    with pg_db_engine.begin() as conn:
        conn.execute(text("SELECT 1"))
    assert not _pgdb.consume_dirty()
    with pg_db_engine.connect() as conn:
        conn.execute(text("INSERT INTO analytics_values (fetched_at,available_at) "
                          "VALUES (CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
        conn.rollback()
    assert not _pgdb.consume_dirty()


def test_dirty_tracking_limits_cleanup_and_handles_other_engines(pg_db_engine):
    from sqlalchemy import event
    from src.core.db_engine import create_db_engine
    from tests import _pgdb
    other = create_db_engine(pg_db_engine.url)
    try:
        with other.begin() as conn:
            conn.execute(text("INSERT INTO analytics_values (fetched_at,available_at) "
                              "VALUES (CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
    finally:
        other.dispose()
    assert _pgdb.consume_dirty()
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("TRUNCATE TABLE"):
            statements.append(statement)

    event.listen(pg_db_engine, "before_cursor_execute", record)
    try:
        _pgdb.truncate_all(pg_db_engine)
    finally:
        event.remove(pg_db_engine, "before_cursor_execute", record)
    assert statements == ["TRUNCATE TABLE analytics_values RESTART IDENTITY CASCADE"]
    with pg_db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM analytics_values")) == 0


def test_dirty_tracking_autocommit_falls_back_to_all_tables(pg_db_engine):
    from tests import _pgdb
    with pg_db_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("INSERT INTO analytics_values (fetched_at,available_at) "
                          "VALUES (CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
    assert _pgdb.consume_dirty()
    assert None in _pgdb._truncate_tables
    _pgdb.truncate_all(pg_db_engine)


def test_shared_postgres_env_settings_hide_admin_secrets(tmp_path):
    from src.config.settings import Settings

    env = tmp_path / ".env"
    env.write_text(
        "POSTGRES_PASSWORD=synthetic-compose-secret\n"
        "NFL_LIVE_TEST_ADMIN_URL=postgresql+psycopg2://u:synthetic-admin-secret@localhost/postgres\n"
        "NFL_LIVE_PG_PORT=5544\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env)
    assert settings.nfl_live_pg_port == 5544
    assert settings.postgres_password.get_secret_value() == "synthetic-compose-secret"
    assert "synthetic-compose-secret" not in repr(settings)
    assert "synthetic-admin-secret" not in repr(settings)
    assert "postgres_password" not in settings.model_dump()
    assert "nfl_live_test_admin_url" not in settings.model_dump()
