"""fresh_only reader path (CHAIN-01): failures surface instead of being swallowed into stale copies."""
import httpx
import pytest

import src.data.mlb as mlb
import src.data.nba as nba
import src.data.nfl as nfl
from src.config import settings
from src.core.resilience import CircuitBreaker

_REQ = httpx.Request("GET", "https://site.api.espn.com/x")
_403 = httpx.HTTPStatusError("403 Forbidden", request=_REQ, response=httpx.Response(403, request=_REQ))
GID = "401000001"

SPORTS = pytest.mark.parametrize("mod", [nfl, nba, mlb], ids=["nfl", "nba", "mlb"])


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for mod in (nfl, nba, mlb):
        monkeypatch.setattr(mod, "espn_circuit_breaker", CircuitBreaker("fo_" + mod.__name__, 50, 60))
        for cache in (mod._scoreboard_cache, mod._live_summary_cache, mod._pregame_summary_cache):
            cache._fresh.clear()
            cache._last_known.clear()


def _patch_retry(monkeypatch, mod, exc=_403):
    calls = []

    async def fake(fn, policy, **kw):
        calls.append(policy)
        raise exc

    monkeypatch.setattr(mod, "retry_with_backoff", fake)
    return calls


def _seed_stale(mod):
    mod._scoreboard_cache._last_known["scoreboard"] = {"games": [], "is_stale": False}
    mod._live_summary_cache._last_known[GID] = {"header": {}, "is_stale": False}


@SPORTS
async def test_fresh_only_scoreboard_raises_despite_stale(monkeypatch, mod):
    _seed_stale(mod)
    _patch_retry(monkeypatch, mod)
    with pytest.raises(httpx.HTTPStatusError):
        await mod.get_scoreboard(fresh_only=True)


@SPORTS
async def test_default_scoreboard_still_serves_stale(monkeypatch, mod):
    _seed_stale(mod)
    _patch_retry(monkeypatch, mod)
    result = await mod.get_scoreboard()
    assert result["is_stale"] is True


@SPORTS
async def test_default_summary_still_serves_stale(monkeypatch, mod):
    _seed_stale(mod)
    _patch_retry(monkeypatch, mod)
    result = await mod._fetch_summary_raw(GID)
    assert result["is_stale"] is True


@SPORTS
async def test_fresh_only_summary_raw_raises_despite_stale(monkeypatch, mod):
    _seed_stale(mod)
    _patch_retry(monkeypatch, mod)
    with pytest.raises(httpx.HTTPStatusError):
        await mod._fetch_summary_raw(GID, fresh_only=True)


@SPORTS
@pytest.mark.parametrize("fn", ["get_game_summary", "get_plays", "get_boxscore"])
async def test_fresh_only_summary_readers_raise_despite_stale(monkeypatch, mod, fn):
    _seed_stale(mod)
    _patch_retry(monkeypatch, mod)
    with pytest.raises(httpx.HTTPStatusError):
        await getattr(mod, fn)(GID, fresh_only=True)


@SPORTS
async def test_fresh_only_makes_single_attempt(monkeypatch, mod):
    calls = _patch_retry(monkeypatch, mod)
    with pytest.raises(httpx.HTTPStatusError):
        await mod.get_scoreboard(fresh_only=True)
    with pytest.raises(httpx.HTTPStatusError):
        await mod._fetch_summary_raw(GID, fresh_only=True)
    assert len(calls) == 2
    assert mod.espn_live_policy().max_retries > 0
    assert all(p.max_retries == 0 for p in calls)


@SPORTS
async def test_default_policy_unchanged_without_fresh_only(monkeypatch, mod):
    calls = _patch_retry(monkeypatch, mod)
    with pytest.raises(httpx.HTTPStatusError):
        await mod.get_scoreboard()
    with pytest.raises(httpx.HTTPStatusError):
        await mod._fetch_summary_raw(GID)
    assert calls[0] is not None and calls[0].max_retries == mod.espn_live_policy().max_retries
    assert calls[1].max_retries == mod.espn_live_policy().max_retries


@SPORTS
async def test_fresh_only_cache_hit_makes_no_attempt(monkeypatch, mod):
    calls = _patch_retry(monkeypatch, mod)
    mod._scoreboard_cache.store("scoreboard", {"games": [], "is_stale": False})
    mod._live_summary_cache.store(GID, {"header": {}, "is_stale": False})
    assert (await mod.get_scoreboard(fresh_only=True))["games"] == []
    assert (await mod._fetch_summary_raw(GID, fresh_only=True))["header"] == {}
    assert calls == []
