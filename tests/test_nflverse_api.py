import pytest
from fastapi.testclient import TestClient

import main
from src.config import settings
from tests._admin_helpers import HDR, add_user, bearer, make_engine_session, override_db

PREFIX = "/analytics/nfl"
EXPECTED = {
    f"{PREFIX}/players/{{espn_id}}/advanced": {"get"},
    f"{PREFIX}/teams/{{espn_team_id}}": {"get"},
    f"{PREFIX}/games/{{espn_game_id}}/outlook": {"get"},
    f"{PREFIX}/pins": {"get", "put"},
    f"{PREFIX}/admin/import-report": {"get"},
}


@pytest.fixture
def schema():
    main.app.openapi_schema = None
    yield main.app.openapi()
    main.app.openapi_schema = None


def test_nfl_analytics_routes_mounted(schema):
    for path, methods in EXPECTED.items():
        assert methods <= set(schema["paths"][path]), path


def test_generic_metric_route_not_shadowed(schema):
    assert "get" in schema["paths"]["/analytics/metrics/{metric_key}"]
    templated = [p for p in schema["paths"] if p.startswith("/analytics/") and "{metric_key}" in p]
    assert templated == ["/analytics/metrics/{metric_key}"]


def test_openapi_schema_generates(schema):
    assert schema["paths"] and "components" in schema


def test_import_report_stays_admin_guarded(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    _, Session = make_engine_session()
    override_db(main.app, Session)
    try:
        client = TestClient(main.app)
        url = f"{PREFIX}/admin/import-report"
        assert client.get(url).status_code == 401
        with Session() as db:
            user = add_user(db, "plain")
            admin = add_user(db, "boss", roles=("admin",))
            plain_h, admin_h = bearer(db, user), bearer(db, admin)
        assert client.get(url, headers={**plain_h, **HDR}).status_code == 403
        assert client.get(url, headers={**admin_h, **HDR}).status_code == 200
        assert client.get(f"{PREFIX}/pins", headers=plain_h).status_code == 200
        assert client.put(f"{PREFIX}/pins", json={"sport": "nfl", "scope": "team", "metric_keys": []}).status_code == 401
    finally:
        main.app.dependency_overrides.clear()
