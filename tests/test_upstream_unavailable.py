"""ESPN refusing or the breaker being open, with no cached copy, returns a retryable 503."""
import httpx
import pytest
from fastapi.testclient import TestClient

import main
import src.data.mlb as mlb
import src.data.nba as nba
import src.data.nfl as nfl
from src.core.resilience import CircuitBreakerOpenError
from src.data.schemas_espn import ESPNDataError

_REQ = httpx.Request("GET", "https://site.api.espn.com/scoreboard")


@pytest.mark.parametrize("exc", [
    httpx.HTTPStatusError("403 Forbidden", request=_REQ, response=httpx.Response(403, request=_REQ)),
    CircuitBreakerOpenError("espn"),
    httpx.ConnectError("boom", request=_REQ),
    ESPNDataError("malformed"),
])
@pytest.mark.parametrize("path,mod,cache", [
    ("/games", nfl, "scoreboard_cache"),
    ("/nba/games", nba, "nba_scoreboard_cache"),
    ("/mlb/games", mlb, "mlb_scoreboard_cache"),
])
def test_scoreboard_upstream_failure_is_503(monkeypatch, exc, path, mod, cache):
    async def fail(fn, policy, **kw):
        raise exc

    mod._scoreboard_cache._fresh.clear()
    mod._scoreboard_cache._last_known.clear()
    getattr(main, cache).clear()
    monkeypatch.setattr(mod, "retry_with_backoff", fail)
    r = TestClient(main.app).get(path)
    assert r.status_code == 503
    assert r.json() == {"error": "The live data source is unavailable right now.", "code": "UPSTREAM_UNAVAILABLE"}
    assert r.headers["retry-after"] == "60"
    assert r.headers["cache-control"] == "no-store"
    assert getattr(main, cache) == {} or "scoreboard" not in getattr(main, cache)


def test_unrelated_errors_stay_500(monkeypatch):
    async def boom():
        raise RuntimeError("bug")

    main.scoreboard_cache.clear()
    monkeypatch.setattr(main.data, "get_scoreboard", boom)
    r = TestClient(main.app, raise_server_exceptions=False).get("/games")
    assert r.status_code == 500
    assert r.json()["code"] == "INTERNAL_ERROR"


@pytest.mark.parametrize("path,cache", [
    ("/games", "scoreboard_cache"),
    ("/nba/games", "nba_scoreboard_cache"),
    ("/mlb/games", "mlb_scoreboard_cache"),
])
def test_capability_unavailable_is_503(monkeypatch, path, cache):
    from src.config.settings import settings
    from src.data import live_gateway
    from src.providers import capabilities
    from src.providers.base import CapabilityUnavailable

    async def down(*a, **kw):
        raise CapabilityUnavailable("chain exhausted")

    live_gateway.reset_last_good()
    getattr(main, cache).clear()
    for mod in (nfl, nba, mlb):  # no reader stale copy either (the gateway's last stale tier)
        mod._scoreboard_cache._fresh.clear()
        mod._scoreboard_cache._last_known.clear()
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    monkeypatch.setattr(capabilities, "execute_capability_tagged", down)
    r = TestClient(main.app).get(path)
    assert r.status_code == 503
    assert r.json() == {"error": "The live data source is unavailable right now.", "code": "UPSTREAM_UNAVAILABLE"}
    assert r.headers["retry-after"] == "60"
    assert r.headers["cache-control"] == "no-store"
    assert "x-live-source" not in r.headers
