"""Admin guard: local router probes (Task 1) and production route enumeration (Task 2)."""
import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from src.api.admin.deps import ADMIN_DEPENDENCIES
from src.config import settings
from tests._admin_helpers import HDR, add_user, bearer, make_engine_session, override_db


def _local_app(Session):
    app = FastAPI()
    probe = APIRouter(prefix="/admin", dependencies=ADMIN_DEPENDENCIES)

    @probe.get("/probe")
    def get_probe():
        return {"ok": True}

    @probe.post("/probe")
    def post_probe():
        return {"ok": True}

    app.include_router(probe)
    override_db(app, Session)
    return app


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    _, Session = make_engine_session()
    db = Session()
    users = {
        "plain": add_user(db, "plain_u"),
        "analyst": add_user(db, "analyst_u", ["analyst"]),
        "admin": add_user(db, "admin_u", ["admin"]),
    }
    yield db, users, TestClient(_local_app(Session))
    db.close()


def test_local_admin_guard_statuses(local):
    db, users, client = local
    assert client.get("/admin/probe").status_code == 401
    assert client.post("/admin/probe", headers=HDR).status_code == 401
    for name in ("plain", "analyst"):
        r = client.get("/admin/probe", headers=bearer(db, users[name]))
        assert r.status_code == 403 and r.json() == {"detail": "forbidden"}
    assert client.get("/admin/probe", headers=bearer(db, users["admin"])).status_code == 200


def test_local_admin_csrf_header(local):
    db, users, client = local
    auth = bearer(db, users["admin"])
    r = client.post("/admin/probe", headers=auth)
    assert r.status_code == 403 and r.json() == {"detail": "csrf_header_required"}
    bad = client.post("/admin/probe", headers={**auth, "X-Requested-With": "other"})
    assert bad.status_code == 403
    assert client.post("/admin/probe", headers={**auth, **HDR}).status_code == 200
    assert client.get("/admin/probe", headers=auth).status_code == 200
    # role is checked first: a plain user without the header still sees forbidden, not csrf
    plain = client.post("/admin/probe", headers=bearer(db, users["plain"]))
    assert plain.json() == {"detail": "forbidden"}


# ---- production wiring (Task 2) ------------------------------------------------------------

import main  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402

BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _admin_endpoints(app):
    """Enumerate via OpenAPI: newer FastAPI exposes included routers as opaque route objects."""
    out = []
    for path, ops in app.openapi()["paths"].items():
        if path.startswith("/admin"):
            filled = "/".join("1" if seg.startswith("{") else seg for seg in path.split("/"))
            for method in sorted(m.upper() for m in ops if m.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}):
                out.append((method, filled))
    return out


def _call(client, method, path, headers):
    kw = {"json": {}} if method in BODY_METHODS else {}
    return client.request(method, path, headers=headers, **kw)


def _violations(app, db, users):
    client = TestClient(app)
    bad = []
    for method, path in _admin_endpoints(app):
        hdr = HDR if method in BODY_METHODS else {}
        if _call(client, method, path, hdr).status_code != 401:
            bad.append((method, path, "anonymous"))
        for name in ("plain", "analyst"):
            if _call(client, method, path, {**hdr, **bearer(db, users[name])}).status_code != 403:
                bad.append((method, path, name))
    return bad


@pytest.fixture
def prod(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)

    async def zero(*a, **k):
        return 0

    monkeypatch.setattr(main, "_resolve_predictions", zero)
    monkeypatch.setattr(main, "_run_sgp_resolution", zero)
    monkeypatch.setattr(main, "_run_parlay_resolution", zero)
    _, Session = make_engine_session()
    db = Session()
    users = {
        "plain": add_user(db, "plain_u"),
        "analyst": add_user(db, "analyst_u", ["analyst"]),
        "admin": add_user(db, "admin_u", ["admin"]),
    }
    get_db = override_db(main.app, Session)
    yield db, users, TestClient(main.app)
    main.app.dependency_overrides.pop(get_db, None)
    db.close()


def test_admin_routes_refuse_anonymous_and_non_admin(prod):
    db, users, client = prod
    endpoints = _admin_endpoints(main.app)
    assert ("POST", "/admin/resolve-predictions") in endpoints
    assert _violations(main.app, db, users) == []
    for method, path in endpoints:
        hdr = HDR if method in BODY_METHODS else {}
        r = _call(client, method, path, {**hdr, **bearer(db, users["admin"])})
        assert r.status_code not in (401, 403), (method, path, r.status_code)


def test_enumeration_negative_control(prod):
    db, users, _ = prod
    app = FastAPI()
    guarded = APIRouter(prefix="/admin", dependencies=ADMIN_DEPENDENCIES)
    guarded.get("/ok")(lambda: {})
    app.include_router(guarded)
    app.get("/admin/unguarded")(lambda: {})
    override_db(app, sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    bad = _violations(app, db, users)
    assert ("GET", "/admin/unguarded", "anonymous") in bad
    assert not any(path == "/admin/ok" for _, path, _ in bad)


def test_admin_mutations_require_csrf_header(prod):
    db, users, client = prod
    auth = bearer(db, users["admin"])
    r = client.post("/admin/resolve-predictions", headers=auth)
    assert r.status_code == 403
    assert r.json() == {"error": "csrf_header_required", "code": "HTTP_403"}
    for method, path in _admin_endpoints(main.app):
        if method in BODY_METHODS:
            got = _call(client, method, path, auth)
            assert got.status_code == 403 and got.json()["error"] == "csrf_header_required", path


def test_resolve_route_requires_admin_in_all_environments(prod, monkeypatch):
    db, users, client = prod
    for env_name in ("development", "production"):
        monkeypatch.setattr(settings, "environment", env_name)
        assert client.post("/admin/resolve-predictions", headers=HDR).status_code == 401
        r = client.post("/admin/resolve-predictions", headers={**HDR, **bearer(db, users["plain"])})
        assert r.status_code == 403
        assert r.json() == {"error": "forbidden", "code": "HTTP_403"}
        ok = client.post("/admin/resolve-predictions", headers={**HDR, **bearer(db, users["admin"])})
        assert ok.status_code == 200 and "unresolved_before" in ok.json()


def test_resolve_route_dev_bypass_is_admin(prod, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", True)
    _, _, client = prod
    assert client.post("/admin/resolve-predictions", headers=HDR).status_code == 200


def test_props_routes_still_development_gated(prod, monkeypatch):
    db, users, client = prod
    monkeypatch.setattr(settings, "environment", "production")
    for path in ("/games/1/props", "/nba/games/1/props", "/mlb/games/1/props"):
        r = client.post(path, headers=bearer(db, users["admin"]))
        assert r.status_code == 403
        assert r.json()["error"] == "This route is only available in development"


def test_analytics_router_mounted(prod):
    _, _, client = prod
    r = client.get("/analytics/metrics/no_such_metric",
                   params={"sport": "nfl", "entity_type": "player", "entity_key": "x"})
    assert r.status_code == 404
    assert r.json() == {"error": "not_found", "code": "HTTP_404"}


def test_players_legacy_routes_unshadowed():
    from starlette.routing import Match

    for path, name in (("/players/123/gamelog", "get_player_gamelog"),
                       ("/nba/players/123/gamelog", "get_nba_player_gamelog")):
        scope = {"type": "http", "path": path, "method": "GET", "root_path": "", "headers": []}
        first = next(r for r in main.app.routes if r.matches(scope)[0] == Match.FULL)
        assert first.name == name, (path, first.name)


def test_openapi_still_generates(prod):
    _, _, client = prod
    main.app.openapi_schema = None
    r = client.get("/openapi.json")
    assert r.status_code == 200 and "/admin/resolve-predictions" in r.json()["paths"]
