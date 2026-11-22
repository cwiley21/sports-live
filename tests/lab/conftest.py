"""Fixtures shared by the Phase 15 lab tests.

These wrap the Phase 13.1 PostgreSQL fixtures in tests/conftest.py (`pg_db_engine`, `pg_session`)
instead of building a second engine strategy. The autouse network blocker and the guarded
TRUNCATE cleanup between tests stay in force: anything a test commits is wiped before the next
test, and anything it leaves uncommitted is rolled back.
"""
import pytest
from sqlalchemy.orm import sessionmaker


@pytest.fixture
def lab_db(pg_session):
    """A Session on the throwaway `nfl_live_test_*` database; rolled back at teardown."""
    try:
        yield pg_session
    finally:
        pg_session.rollback()


@pytest.fixture
def lab_client(pg_db_engine):
    """TestClient whose `get_db` opens its own sessions on the test database.

    Each request gets a fresh Session (exactly as in production), so it only sees COMMITTED data:
    seed with `seed_league(lab_db)` (which commits) or call `lab_db.commit()` first.
    """
    from main import app
    from tests._admin_helpers import client_for, override_db

    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    get_db = override_db(app, factory)
    try:
        yield client_for(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
