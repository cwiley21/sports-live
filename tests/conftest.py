"""Shared pytest fixtures.

`_block_network` makes any real httpx network use fail fast so tests can never
silently hit ESPN / the Odds API. Mark a test `@pytest.mark.network` to opt out.
It patches the httpx *transports*, not Client.send, so Starlette's TestClient
(which uses its own in-process transport) keeps working.


Tests must never touch the live DB: `main.py` runs `init_db()` at import, and `.env` points
DATABASE_URL at the real database. Override it here, before any test module imports `main`
or `src.config.settings` (environment variables win over `.env` in pydantic-settings).
"""
import os
# Existing suites exercise user routes without tokens, so they opt in to the dev bypass.
# Direct assignment so a developer .env/shell value cannot disable it. Auth tests turn it off
# via monkeypatch.setattr(settings, 'auth_dev_bypass', False).
os.environ["ENVIRONMENT"] = "development"
os.environ["AUTH_DEV_BYPASS"] = "true"

import httpx  # noqa: E402
import pytest  # noqa: E402

_DB_NAME = pytest.StashKey[str]()


def pytest_configure(config):
    config.addinivalue_line("markers", "network: test is allowed to use the real network")
    from tests import _pgadmin, _pgdb
    from src.core.migrations import upgrade_to_head

    try:
        _pgadmin.sweep_stale_test_databases()
        name = _pgadmin.create_test_database()
        config.stash[_DB_NAME] = name
        url = _pgadmin.test_database_url(name)
        # Never print this value; environment beats the live dotenv setting.
        os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
        upgrade_to_head(url)
        _pgdb.install_dirty_tracking()
    except Exception:
        # DBAPI/configuration exceptions can include passwords. Expose only the
        # action needed, not the raw exception or a chained traceback.
        raise pytest.UsageError(
            "PostgreSQL test database setup failed. Start Postgres: docker compose up -d db; "
            "check NFL_LIVE_TEST_ADMIN_URL (see docs/POSTGRES.md)."
        ) from None


def pytest_unconfigure(config):
    name = config.stash.get(_DB_NAME, None)
    if name is None:
        return
    from tests import _pgadmin, _pgdb
    try:
        if _pgdb._engine is not None:
            _pgdb._engine.dispose()
        _pgadmin.drop_test_database(name)
    except Exception:
        import warnings
        warnings.warn("Could not remove disposable PostgreSQL test database; next run sweeps it.",
                      RuntimeWarning, stacklevel=1)


def pytest_terminal_summary(terminalreporter):
    from tests import _pgdb
    count = len(terminalreporter.stats.get("passed", ())) + len(terminalreporter.stats.get("failed", ()))
    average = 1000 * _pgdb.truncate_seconds / max(_pgdb.truncate_count, 1)
    terminalreporter.write_line(f"pg truncates: {_pgdb.truncate_count} of {count} tests "
                                f"({average:.1f} ms average)")


@pytest.fixture(autouse=True)
def _truncate_db():
    from tests._pgdb import consume_dirty, pg_engine, truncate_all
    if consume_dirty():
        truncate_all(pg_engine())
    try:
        yield
    finally:
        # Some older tests forget to close one of their independently-created
        # sessions. Roll those back now; otherwise uncommitted rows retain locks
        # even when no committed write requires TRUNCATE before the next test.
        from sqlalchemy.orm import close_all_sessions
        close_all_sessions()


@pytest.fixture(scope="session")
def pg_db_engine():
    from tests._pgdb import pg_engine
    return pg_engine()


@pytest.fixture
def pg_session(pg_db_engine):
    from sqlalchemy.orm import Session
    with Session(bind=pg_db_engine, expire_on_commit=False) as session:
        yield session


@pytest.fixture(autouse=True)
def _block_network(request, monkeypatch):
    if request.node.get_closest_marker("network"):
        return

    def _sync_blocked(self, request):  # noqa: ARG001
        raise RuntimeError("real network blocked in tests")

    async def _async_blocked(self, request):  # noqa: ARG001
        raise RuntimeError("real network blocked in tests")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _sync_blocked)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _async_blocked)


@pytest.fixture(autouse=True)
def _isolate_shared_upstream_cache():
    """Process-wide shared payload caches must not leak between tests."""
    from src.data.scoreboards import raw_scoreboards
    from src.data.odds import _forced_refresh_at, _league_odds_cache
    for cache in (raw_scoreboards, _league_odds_cache):
        cache._fresh.clear()
        cache._last_known.clear()
    _forced_refresh_at.clear()


# every Phase 11 registry module must expose snapshot_state() and restore_state(state)
@pytest.fixture(autouse=True)
def _isolate_phase11_registries():
    """Snapshot/restore process-wide Phase 11 registries; modules not yet written are skipped."""
    from tests._registries import restore_registries, snapshot_registries
    saved = snapshot_registries()
    try:
        yield
    finally:
        restore_registries(saved)


@pytest.fixture
def lab_db(pg_session):
    """A Session on the throwaway `nfl_live_test_*` database; rolled back at teardown."""
    try:
        yield pg_session
    finally:
        pg_session.rollback()
