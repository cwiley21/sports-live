"""Standings service and public route tests. ESPN is served from recorded fixtures through
httpx.MockTransport; no network is used."""
import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from src.core import upstream
from src.core.resilience import RetryPolicy, espn_circuit_breaker
from src.data import standings_service as svc
from src.data.standings_models import BracketResponse, StandingsResponse
from src.providers.espn import transport as espn_transport

FIX = Path(__file__).parent / "fixtures" / "standings"
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


def _fixture(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


class FakeEspn:
    """MockTransport handler: serves standings and per-day scoreboard fixtures, records requests."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.fail = False
        self.mlb_top_season = None
        self.scoreboards: dict[str, dict] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail:
            return httpx.Response(500, json={"error": "boom"})
        path = request.url.path
        params = request.url.params
        if "standings" in path:
            sport = "nfl" if "/nfl/" in path else "nba" if "/nba/" in path else "mlb"
            data = _fixture(f"{sport}_standings")
            if sport == "mlb" and self.mlb_top_season:
                data["season"] = {"year": self.mlb_top_season}
            return httpx.Response(200, json=data)
        sport = "nfl" if "/nfl/" in path else "nba" if "/nba/" in path else "mlb"
        if sport in self.scoreboards and "dates" not in params:
            return httpx.Response(200, json=self.scoreboards[sport])
        day = params.get("dates")
        if day:
            f = FIX / "bracket" / f"{sport}_{day}.json"
            if f.exists():
                return httpx.Response(200, json=json.loads(f.read_text(encoding="utf-8")))
        return httpx.Response(200, json={"events": []})

    def count(self, text):
        return sum(1 for r in self.requests if text in str(r.url))


@pytest.fixture
def espn(monkeypatch):
    fake = FakeEspn()

    @asynccontextmanager
    async def factory(*, timeout=5.0, provider="espn"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            yield client

    monkeypatch.setattr(espn_transport, "upstream_client", factory)
    monkeypatch.setattr(svc, "espn_live_policy", lambda: RetryPolicy(max_retries=0, base_delay=0, timeout=1))
    monkeypatch.setattr(svc, "_now", lambda: NOW)
    for cache in (svc._standings_cache, svc._season_cache, svc._bracket_live_cache,
                  svc._bracket_final_cache, svc._default_sport_cache):
        cache._fresh.clear()
        cache._last_known.clear()
    upstream._inflight.clear()
    espn_circuit_breaker.record_success()
    yield fake
    espn_circuit_breaker.record_success()
    upstream._inflight.clear()


def _expire(*caches):
    for cache in caches:
        cache._fresh.clear()


# ---------------------------------------------------------------- service: standings

async def test_resolves_group_season_not_top_level(espn):
    espn.mlb_top_season = 2027
    resp = await svc.get_standings("mlb")
    assert isinstance(resp, StandingsResponse)
    assert resp.season == 2026 and resp.chip == "2026 final"
    payload_reqs = [r for r in espn.requests if "standings" in r.url.path and r.url.params.get("season")]
    assert payload_reqs and all(r.url.params["season"] == "2026" for r in payload_reqs)
    # the resolution read never carries a season, and it is not the payload
    assert any("season" not in r.url.params for r in espn.requests)


async def test_fresh_hit_does_not_rerequest(espn):
    await svc.get_standings("mlb")
    before = len(espn.requests)
    again = await svc.get_standings("mlb")
    assert len(espn.requests) == before
    assert again.is_stale is False


async def test_stale_fallback_sets_is_stale(espn):
    first = await svc.get_standings("mlb", 2026)
    assert first.is_stale is False
    _expire(svc._standings_cache)
    espn.fail = True
    stale = await svc.get_standings("mlb", 2026)
    assert stale.is_stale is True
    assert stale.season == 2026


# DB has no finals in this test, so the ESPN path decides.
async def test_unavailable_without_copy(espn):
    espn.fail = True
    with pytest.raises(svc.StandingsUnavailable):
        await svc.get_standings("mlb", 2026)
    with pytest.raises(svc.StandingsUnavailable):
        await svc.get_standings("nfl")  # resolution itself fails


async def test_invalid_sport_rejected(espn):
    with pytest.raises(ValueError):
        await svc.get_standings("nhl", 2026)


# ---------------------------------------------------------------- service: bracket

async def test_bracket_builds_and_caches_final(espn):
    resp = await svc.get_bracket("mlb")
    assert isinstance(resp, BracketResponse)
    assert resp.season == 2026 and resp.phase == "offseason"
    assert [r.name for r in resp.rounds][-1] == "World Series"
    before = len(espn.requests)
    await svc.get_bracket("mlb")
    assert len(espn.requests) == before
    assert svc.bracket_ttl(resp.phase) == svc.settings.cache_ttl_bracket_final
    assert svc.bracket_ttl("postseason") == svc.settings.cache_ttl_bracket_live


async def test_bracket_stale_and_unavailable(espn):
    espn.fail = True
    with pytest.raises(svc.StandingsUnavailable):
        await svc.get_bracket("mlb")
    espn.fail = False
    await svc.get_bracket("mlb")
    _expire(svc._bracket_final_cache, svc._bracket_live_cache)
    espn.fail = True
    stale = await svc.get_bracket("mlb")
    assert stale.is_stale is True


async def test_bracket_concurrent_calls_coalesce(espn):
    a, b = await asyncio.gather(svc.get_bracket("mlb", 2026), svc.get_bracket("mlb", 2026))
    assert a.rounds and a.model_dump() == b.model_dump()
    days = [r for r in espn.requests if "scoreboard" in r.url.path and r.url.params.get("dates")]
    assert len(days) == len({r.url.params["dates"] for r in days})  # each day fetched once


# ---------------------------------------------------------------- service: default sport

def _board(*dates, state="pre"):
    return {"events": [{"date": d, "status": {"type": {"state": state}}} for d in dates]}


async def test_default_sport_soonest_and_tiebreak(espn):
    espn.scoreboards = {
        "nfl": _board("2026-11-29T18:00Z"),
        "nba": _board("2026-11-28T01:00Z"),
        "mlb": _board("2026-11-28T01:00Z"),
    }
    assert await svc.get_default_sport(NOW) == "nba"  # NBA wins the tie with MLB
    _expire(svc._default_sport_cache)
    espn.scoreboards["nfl"] = _board("2026-11-27T20:00Z")
    assert await svc.get_default_sport(NOW) == "nfl"


async def test_default_sport_ignores_non_scheduled_and_falls_back(espn):
    espn.scoreboards = {
        "nfl": _board("2026-11-29T18:00Z", state="post"),
        "nba": _board("2026-11-28T01:00Z", state="in"),
        "mlb": _board("2026-12-02T01:00Z"),
    }
    assert await svc.get_default_sport(NOW) == "mlb"
    _expire(svc._default_sport_cache)
    espn.fail = True
    assert await svc.get_default_sport(NOW) == "nfl"


# ---------------------------------------------------------------- routes

@pytest.fixture
def client(espn):
    from fastapi.testclient import TestClient
    from main import app

    return TestClient(app)


def _keys(obj):
    return set(obj) if isinstance(obj, dict) else set()


def test_standings_route_ok_and_strict(client):
    r = client.get("/standings/mlb")
    assert r.status_code == 200
    body = r.json()
    StandingsResponse.model_validate(body)  # strict: extra keys would raise
    assert body["season"] == 2026 and body["is_stale"] is False
    assert r.headers["Cache-Control"] == f"public, max-age={svc.settings.cache_ttl_standings}"
    assert "Accept-Encoding" in r.headers["Vary"]


def test_bracket_route_ok_and_cache_header(client):
    r = client.get("/standings/mlb/bracket")
    assert r.status_code == 200
    BracketResponse.model_validate(r.json())
    assert r.headers["Cache-Control"] == f"public, max-age={svc.settings.cache_ttl_bracket_final}"


def test_invalid_params_422(client):
    assert client.get("/standings/xyz").status_code == 422
    assert client.get("/standings/nfl?season=1").status_code == 422
    assert client.get("/standings/nfl/bracket?season=3000").status_code == 422


def test_post_is_405(client):
    assert client.post("/standings/nfl").status_code == 405


def test_stale_route_flag(client, espn):
    assert client.get("/standings/mlb?season=2026").status_code == 200
    _expire(svc._standings_cache)
    espn.fail = True
    r = client.get("/standings/mlb?season=2026")
    assert r.status_code == 200 and r.json()["is_stale"] is True


# DB has no finals in this test, so the ESPN path decides.
def test_unavailable_503_is_generic(client, espn):
    espn.fail = True
    for path in ("/standings/nfl", "/standings/mlb?season=2026", "/standings/mlb/bracket"):
        r = client.get(path)
        assert r.status_code == 503
        assert r.json()["error"] == "Standings are unavailable right now."
        text = r.text.lower()
        assert "http://" not in text and "https://" not in text and "espn" not in text


def test_default_sport_route(client, espn):
    espn.scoreboards = {"mlb": _board("2026-11-28T01:00Z")}
    r = client.get("/standings/default-sport")
    assert r.status_code == 200
    assert r.json() == {"sport": "mlb"}
    assert "public" in r.headers["Cache-Control"]
