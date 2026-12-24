"""Live gateway tests: ESPN error classification and defaults (later plans append)."""
import json
import httpx
import pytest

from src.config.settings import Settings
from src.core.resilience import CircuitBreakerOpenError
from src.data.schemas_espn import ESPNDataError
from src.providers.base import ProviderRefused, ProviderThrottled, ProviderTransientError
from src.providers.espn.adapter import _call, _call_live


def _status_error(code):
    req = httpx.Request("GET", "https://secret.invalid/path?key=abc")
    return httpx.HTTPStatusError("boom", request=req, response=httpx.Response(code, request=req))


def _raiser(exc):
    async def fn():
        raise exc
    return lambda: fn()


def test_live_fallback_default_is_false():
    assert Settings.model_fields["live_fallback_enabled"].default is False


@pytest.mark.asyncio
@pytest.mark.parametrize("exc,expected", [
    (_status_error(403), ProviderRefused),
    (_status_error(401), ProviderRefused),
    (_status_error(429), ProviderThrottled),
    (_status_error(500), ProviderTransientError),
    (_status_error(503), ProviderTransientError),
    (httpx.ReadTimeout("t"), ProviderTransientError),
    (httpx.ConnectError("c"), ProviderTransientError),
    (CircuitBreakerOpenError("espn"), ProviderTransientError),
    (ESPNDataError("bad"), ProviderTransientError),
    (httpx.RemoteProtocolError("server disconnected"), ProviderTransientError),
    (httpx.ProxyError("proxy"), ProviderTransientError),
    (json.JSONDecodeError("Expecting value", "<html>", 0), ProviderTransientError),
])
async def test_classification_maps_to_transient(exc, expected):
    with pytest.raises(expected) as info:
        await _call_live(_raiser(exc))
    assert isinstance(info.value, ProviderTransientError)
    assert "secret.invalid" not in str(info.value) and "abc" not in str(info.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [_status_error(404), KeyError("k"), ValueError("v")])
async def test_classification_leaves_non_transient(exc):
    with pytest.raises(type(exc)):
        await _call_live(_raiser(exc))


@pytest.mark.asyncio
async def test_legacy_call_still_reraises_403():
    with pytest.raises(httpx.HTTPStatusError):
        await _call(_raiser(_status_error(403)))


# ============================================================================ gateway (plan 29-05)
import copy as _copy
import re as _re

import src.data.mlb as _mlb
import src.data.nfl as _nfl
from src.config.settings import settings as _settings
from src.core import live_status
from src.data import live_gateway
from src.providers import base as _base, capabilities as _caps, registry as _registry
from src.providers.base import CapabilityUnavailable, ProviderSpec


def _game(gid="g1", state="in", home=21, away=7, **extra):
    game = {"id": gid, "homeTeam": {"score": home}, "awayTeam": {"score": away},
            "status": {"state": state}, "isLive": state == "in"}
    game.update(extra)
    return game


def _board(*games, **extra):
    return {"games": list(games), "is_stale": False, **extra}


class _Fake:
    def __init__(self, body=None, error=None):
        self.body, self.error, self.calls = body, error, []

    def _go(self, name, **kw):
        self.calls.append((name, kw))
        if self.error:
            raise self.error
        return _copy.deepcopy(self.body)

    async def fetch_live_scoreboard(self, sport, *, request_context):
        return self._go("scoreboard")

    async def fetch_game_summary(self, sport, game_key, *, request_context):
        return self._go("summary", game_key=game_key)

    async def fetch_live_plays(self, sport, game_key, limit=50, offset=0, *, request_context):
        return self._go("plays", game_key=game_key, limit=limit, offset=offset)

    async def fetch_live_boxscore(self, sport, game_key, *, request_context):
        return self._go("boxscore", game_key=game_key)


_LIVE_CAPS = frozenset({_base.LIVE_SCOREBOARD, _base.GAME_SUMMARY, _base.LIVE_PLAYS, _base.LIVE_BOXSCORE})


@pytest.fixture(autouse=True)
def _gw_clean():
    live_gateway.reset_last_good()
    live_status.score_guard.reset()
    yield
    live_gateway.reset_last_good()
    live_status.score_guard.reset()


@pytest.fixture(autouse=True)
def _no_id_translation(monkeypatch):
    """These tests exercise chain order with made-up fallback ids; id mapping has its own suite
    (tests/test_id_map_gateway.py), so translation passes bodies through here."""
    monkeypatch.setattr(live_gateway, "_translate_commit",
                        lambda session, sport, provider, capability, body, allow_writes, *rest:
                        (body, 0, False))


@pytest.fixture()
def chain(monkeypatch):
    """Real ESPN route first, then a fake fallback registered after it; switch ON."""
    reg, routes = _registry.snapshot_state(), _caps.snapshot_state()
    _registry.ensure_loaded()
    fake = _Fake(body=_board(_game("f1")))
    _registry.register_provider(ProviderSpec(
        key="fakeprov", label="fake", capabilities=_LIVE_CAPS, sports=frozenset({"nfl", "nba", "mlb"}),
        pool="fakeprov", breaker_name="fakeprov", adapter=fake))
    for cap in _LIVE_CAPS:
        for sport in ("nfl", "nba", "mlb"):
            _caps.add_route(sport, cap, "fakeprov")
    monkeypatch.setattr(_settings, "live_fallback_enabled", True)
    yield fake
    _registry.restore_state(reg)
    _caps.restore_state(routes)


def _espn_reader(monkeypatch, mod=_nfl, body=None, error=None, record=None):
    async def reader(*a, **kw):
        if record is not None:
            record.append(kw)
        if error is not None:
            raise error
        return _copy.deepcopy(body)
    for name in ("get_scoreboard", "get_game_summary", "get_plays", "get_boxscore"):
        monkeypatch.setattr(mod, name, reader)


_FAILURES = [_status_error(401), _status_error(403), _status_error(429), _status_error(500),
             httpx.ReadTimeout("t"), CircuitBreakerOpenError("espn"), ESPNDataError("bad"),
             httpx.RemoteProtocolError("server disconnected"),
             json.JSONDecodeError("Expecting value", "<html>", 0)]


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", _FAILURES)
async def test_gateway_falls_through_to_fallback(chain, monkeypatch, exc):
    _espn_reader(monkeypatch, error=exc)
    result = await live_gateway.for_sport("nfl").scoreboard()
    assert result.source == "fakeprov" and result.freshness == "fresh"
    assert result.body["games"][0]["id"] == "f1"


@pytest.mark.asyncio
async def test_gateway_fresh_only_flag_and_reader_stale_not_served(chain, monkeypatch):
    seen = []
    _espn_reader(monkeypatch, error=_status_error(403), record=seen)
    result = await live_gateway.for_sport("nfl").scoreboard()
    assert seen and all(kw.get("fresh_only") is True for kw in seen)
    assert result.source == "fakeprov"


@pytest.mark.asyncio
async def test_gateway_order_espn_then_fake_then_stale_then_unavailable(chain, monkeypatch):
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, body=_board(_game("e1")))
    first = await gw.scoreboard()
    assert (first.source, first.freshness) == ("espn", "fresh")
    _espn_reader(monkeypatch, error=_status_error(500))
    chain.error = ProviderTransientError("down")
    again = await gw.scoreboard()
    assert (again.source, again.freshness) == ("espn", "stale")
    assert again.body["games"][0]["id"] == "e1"
    with pytest.raises(CapabilityUnavailable):
        await gw.summary("nothing-stored")


@pytest.mark.asyncio
async def test_gateway_order_stale_copy_from_fake_source(chain, monkeypatch):
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, error=_status_error(500))
    ok = await gw.scoreboard()
    assert ok.source == "fakeprov"
    chain.error = ProviderTransientError("down")
    stale = await gw.scoreboard()
    assert (stale.source, stale.freshness) == ("fakeprov", "stale")


@pytest.mark.asyncio
async def test_gateway_order_reader_stale_tier_after_chain_and_last_good(chain, monkeypatch):
    """WR-02: no gateway copy yet (restart / unopened game) -> the reader's poller-filled stale copy."""
    real_get_scoreboard = _nfl.get_scoreboard
    seen = []

    async def reader(*a, **kw):
        seen.append(kw)
        if kw.get("stale_only"):
            return await real_get_scoreboard(stale_only=True)
        raise _status_error(500)

    monkeypatch.setattr(_nfl, "get_scoreboard", reader)
    _nfl._scoreboard_cache.store("scoreboard", _board(_game("r1", state="in")))
    _nfl._scoreboard_cache._fresh.clear()
    chain.error = ProviderTransientError("down")
    try:
        result = await live_gateway.for_sport("nfl").scoreboard()
        assert (result.source, result.freshness) == ("espn", "stale")
        assert result.body["games"][0]["id"] == "r1"
        assert any(kw.get("stale_only") for kw in seen)
        assert live_gateway.last_good_size() == 0  # reader copy is served, never stored
    finally:
        _nfl._scoreboard_cache._fresh.clear()
        _nfl._scoreboard_cache._last_known.clear()


@pytest.mark.asyncio
async def test_reader_stale_only_never_touches_network(monkeypatch):
    from src.core.resilience import NoStaleCopyError

    async def boom(*a, **kw):
        raise AssertionError("stale_only must not fetch")

    monkeypatch.setattr(_nfl, "fetch_scoreboard", boom)
    _nfl._scoreboard_cache._fresh.clear()
    _nfl._scoreboard_cache._last_known.clear()
    with pytest.raises(NoStaleCopyError):
        await _nfl.get_scoreboard(stale_only=True)


def _clear_summary_caches(mod):
    for cache in (mod._live_summary_cache, mod._pregame_summary_cache):
        cache._fresh.clear()
        cache._last_known.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize("sport", ["nfl", "nba"])
async def test_reader_stale_only_pregame_summary_skips_previous_leaders_network(monkeypatch, sport):
    """Review iter-2 WR-01: the stale tier never calls ESPN for last-game leaders."""
    import pathlib

    import src.data.nba as _nba

    mod = {"nfl": _nfl, "nba": _nba}[sport]
    fixture = pathlib.Path(__file__).parent / "fixtures" / f"espn_{sport}_summary_pre.json"
    body = json.loads(fixture.read_text(encoding="utf-8"))
    body.pop("leaders", None)  # pre-game with no leaders -> last-game leaders lookup
    gid = body["header"]["id"]

    async def boom(*a, **kw):
        raise AssertionError("stale_only must not touch the network")

    monkeypatch.setattr(mod.espn_transport, "get_json", boom)
    monkeypatch.setattr(mod, "retry_with_backoff", boom)
    mod._get_previous_game_leaders.cache_clear()
    _clear_summary_caches(mod)
    try:
        mod._pregame_summary_cache._last_known[gid] = body  # stale copy only, nothing fresh
        summary = await mod.get_game_summary(gid, stale_only=True)
        assert summary["leaders"] == []
    finally:
        _clear_summary_caches(mod)


@pytest.mark.asyncio
@pytest.mark.parametrize("sport", ["nfl", "nba", "mlb"])
@pytest.mark.parametrize("first,second", [("in", "post"), ("post", "in")])
async def test_reader_summary_tiers_keep_only_newest_state(monkeypatch, sport, first, second):
    """Review iter-2 WR-02: a stored final drops the older "in" snapshot (and vice versa)."""
    import src.data.nba as _nba

    mod = {"nfl": _nfl, "nba": _nba, "mlb": _mlb}[sport]
    gid = "401999123"

    def body(state):
        return {"header": {"id": gid, "competitions": [{"status": {"type": {"state": state}}}]}}

    queue = [body(first), body(second)]

    async def fake_retry(fn, policy, **kw):
        return queue.pop(0)

    monkeypatch.setattr(mod, "retry_with_backoff", fake_retry)
    monkeypatch.setattr(mod, "validate_summary", lambda data: None)
    _clear_summary_caches(mod)
    try:
        await mod._fetch_summary_raw(gid, require_fresh=True)
        await mod._fetch_summary_raw(gid, require_fresh=True)

        def state_of(data):
            return data["header"]["competitions"][0]["status"]["type"]["state"]

        assert state_of(await mod._fetch_summary_raw(gid, stale_only=True)) == second
        for cache in (mod._live_summary_cache, mod._pregame_summary_cache):
            cache._fresh.clear()  # force the stale tier itself
        stale = await mod._fetch_summary_raw(gid, stale_only=True)
        assert state_of(stale) == second
        assert stale["is_stale"] is True
    finally:
        _clear_summary_caches(mod)


def test_fresh_or_stale_cache_discard_drops_both_tiers():
    from src.core.resilience import FreshOrStaleCache

    cache = FreshOrStaleCache(ttl_seconds=60)
    cache.store("k", {"v": 1})
    cache.discard("k")
    cache.discard("missing")  # no-op
    assert cache.get_fresh("k") is None
    assert cache.get_stale("k") is None


@pytest.mark.asyncio
async def test_memoize_peek_reads_cache_without_calling():
    """Review iter-2 WR-01: `peek` returns a copy of the memo entry and never calls through."""
    from src.core.upstream import memoize

    calls = []

    @memoize(ttl_seconds=60, maxsize=8)
    async def fn(a, b):
        calls.append((a, b))
        return [{"v": a}]

    assert fn.peek("x", None) is None
    assert calls == []
    first = await fn("x", None)
    peeked = fn.peek("x", None)
    assert peeked == first == [{"v": "x"}]
    peeked[0]["v"] = "mutated"
    assert fn.peek("x", None) == [{"v": "x"}]
    assert calls == [("x", None)]


@pytest.mark.asyncio
async def test_gateway_stale_tier_store_is_deepcopy_bounded_and_keyed(chain, monkeypatch):
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, body=_board(_game("e1")))
    res = await gw.scoreboard()
    res.body["games"][0]["homeTeam"]["score"] = 999
    _espn_reader(monkeypatch, error=_status_error(500))
    chain.error = ProviderTransientError("down")
    assert (await gw.scoreboard()).body["games"][0]["homeTeam"]["score"] == 21
    # failed attempts never write
    size = live_gateway.last_good_size()
    with pytest.raises(CapabilityUnavailable):
        await gw.boxscore("x")
    assert live_gateway.last_good_size() == size
    # bound
    for i in range(300):
        live_gateway.store(("nfl", "k", i), "espn", {"i": i})
    assert live_gateway.last_good_size() == 256 + size


@pytest.mark.asyncio
async def test_gateway_budgeted_fallback_is_skipped_not_500(chain, monkeypatch):
    """WR-05: a budgeted live route with no resolver is skipped; the chain still reaches stale/503."""
    budgeted = _Fake(body=_board(_game("b1")))
    _registry.register_provider(ProviderSpec(
        key="budgetprov", label="budgeted", capabilities=_LIVE_CAPS, sports=frozenset({"nfl"}),
        pool="budgetprov", breaker_name="budgetprov", adapter=budgeted, budget_kind="persisted_counter",
        budget_period="day", request_costs={op: 1 for op in ("fetch_live_scoreboard", "fetch_game_summary",
                                         "fetch_live_plays", "fetch_live_boxscore")}))
    _caps.add_route("nfl", _base.LIVE_SCOREBOARD, "budgetprov")
    _espn_reader(monkeypatch, error=_status_error(500))
    chain.error = ProviderTransientError("down")
    with pytest.raises(CapabilityUnavailable) as info:
        await live_gateway.for_sport("nfl").scoreboard()
    assert budgeted.calls == []
    assert any("budgetprov: skipped" in c for c in info.value.causes)


def test_last_good_plays_paging_cannot_evict_scoreboard_or_summary():
    """WR-04: each capability has its own bound, so plays offsets never flush other entries."""
    live_gateway.store(("nfl", _base.LIVE_SCOREBOARD), "espn", {"games": []})
    live_gateway.store(("nfl", _base.GAME_SUMMARY, "g1"), "espn", {"id": "g1"})
    for offset in range(live_gateway.LAST_GOOD_MAX + 50):
        live_gateway.store(("nfl", _base.LIVE_PLAYS, "g1", 50, offset), "espn", {"plays": []})
    assert live_gateway.get(("nfl", _base.LIVE_SCOREBOARD)) is not None
    assert live_gateway.get(("nfl", _base.GAME_SUMMARY, "g1")) is not None
    assert live_gateway.get(("nfl", _base.LIVE_PLAYS, "g1", 50, 0)) is None  # oldest plays evicted


@pytest.mark.asyncio
async def test_gateway_stale_tier_plays_keys_do_not_collide_and_reach_port(chain, monkeypatch):
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, error=_status_error(500))
    chain.body = {"plays": [1]}
    await gw.plays("g", 10, 0)
    assert chain.calls[-1][1] == {"game_key": "g", "limit": 10, "offset": 0}
    chain.body = {"plays": [2]}
    await gw.plays("g", 10, 10)
    chain.error = ProviderTransientError("down")
    assert (await gw.plays("g", 10, 0)).body == {"plays": [1]}
    assert (await gw.plays("g", 10, 10)).body == {"plays": [2]}
    with pytest.raises(CapabilityUnavailable):
        await gw.plays("g", 20, 0)


@pytest.mark.asyncio
async def test_gateway_stale_tier_recovery_replaces_copy(chain, monkeypatch):
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, body=_board(_game("e1", home=1)))
    await gw.scoreboard()
    _espn_reader(monkeypatch, error=_status_error(500))
    chain.error = ProviderTransientError("down")
    assert (await gw.scoreboard()).freshness == "stale"
    assert (await gw.scoreboard()).freshness == "stale"
    _espn_reader(monkeypatch, body=_board(_game("e1", home=5)))
    fresh = await gw.scoreboard()
    assert fresh.freshness == "fresh" and fresh.body["games"][0]["homeTeam"]["score"] == 5
    _espn_reader(monkeypatch, error=_status_error(500))
    assert (await gw.scoreboard()).body["games"][0]["homeTeam"]["score"] == 5


@pytest.mark.asyncio
async def test_gateway_stale_tier_espn_only_production_shape(monkeypatch):
    monkeypatch.setattr(_settings, "live_fallback_enabled", True)
    _registry.ensure_loaded()
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, body=_board(_game("e1")))
    await gw.scoreboard()
    _espn_reader(monkeypatch, error=_status_error(403))
    assert (await gw.scoreboard()).freshness == "stale"
    with pytest.raises(CapabilityUnavailable):
        await gw.boxscore("nope")


@pytest.mark.asyncio
async def test_gateway_no_leak_in_causes(chain, monkeypatch):
    _espn_reader(monkeypatch, error=_status_error(500))
    chain.error = ProviderTransientError("boom apiKey=SECRET123 key=SECRET123")
    with pytest.raises(CapabilityUnavailable) as err:
        await live_gateway.for_sport("nfl").boxscore("z")
    for cause in err.value.causes:
        assert "http" not in cause and not _re.search(r"=[^*]", cause) and len(cause) <= 260
        assert "SECRET123" not in cause


@pytest.mark.asyncio
async def test_gateway_concurrent_same_key_single_entry(chain, monkeypatch):
    import asyncio
    _espn_reader(monkeypatch, body=_board(_game("e1")))
    gw = live_gateway.for_sport("nfl")
    await asyncio.gather(gw.scoreboard(), gw.scoreboard())
    assert live_gateway.last_good_size() == 1


@pytest.mark.asyncio
async def test_gateway_switch_off_calls_readers_default_and_no_fake(chain, monkeypatch):
    monkeypatch.setattr(_settings, "live_fallback_enabled", False)
    seen = []
    _espn_reader(monkeypatch, body=_board(_game("e1"), is_stale=True), record=seen)
    result = await live_gateway.for_sport("nfl").scoreboard()
    assert (result.source, result.freshness) == ("espn", "stale")
    assert seen == [{}] and chain.calls == []


@pytest.mark.asyncio
async def test_gateway_switch_off_raises_raw_error(chain, monkeypatch):
    monkeypatch.setattr(_settings, "live_fallback_enabled", False)
    _espn_reader(monkeypatch, error=_status_error(403))
    with pytest.raises(httpx.HTTPStatusError):
        await live_gateway.for_sport("nfl").scoreboard()
    assert chain.calls == []


@pytest.mark.asyncio
async def test_gateway_switch_read_at_call_time(chain, monkeypatch):
    _espn_reader(monkeypatch, error=_status_error(403))
    gw = live_gateway.for_sport("nfl")
    assert (await gw.scoreboard()).source == "fakeprov"
    monkeypatch.setattr(_settings, "live_fallback_enabled", False)
    with pytest.raises(httpx.HTTPStatusError):
        await gw.scoreboard()


@pytest.mark.asyncio
async def test_gateway_switch_off_body_unchanged(chain, monkeypatch):
    monkeypatch.setattr(_settings, "live_fallback_enabled", False)
    gw = live_gateway.for_sport("nfl")
    b1 = _board(_game("g1", state="weird", home=21))
    b1["games"][0]["isLive"] = True
    _espn_reader(monkeypatch, body=b1)
    r1 = await gw.scoreboard()
    b2 = _board(_game("g1", state="weird", home=17))
    b2["games"][0]["isLive"] = True
    _espn_reader(monkeypatch, body=b2)
    r2 = await gw.scoreboard()
    assert r1.body == b1 and r2.body == b2
    assert r2.body["games"][0]["status"]["state"] == "weird"
    assert r2.body["games"][0]["homeTeam"]["score"] == 17
    assert len(live_status.score_guard) == 0
    assert live_gateway.last_good_size() == 0


@pytest.mark.asyncio
async def test_gateway_guard_holds_score_and_normalises_unknown(chain, monkeypatch):
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, body=_board(_game("g1", home=21)))
    await gw.scoreboard()
    weird = _game("g1", state="weird", home=17)
    weird["isLive"] = True
    _espn_reader(monkeypatch, body=_board(weird))
    game = (await gw.scoreboard()).body["games"][0]
    assert game["homeTeam"]["score"] == 21
    assert game["status"]["state"] == "unknown" and game["isLive"] is False
    none_state = _game("g2", state=None)
    _espn_reader(monkeypatch, body=_board(none_state))
    assert (await gw.scoreboard()).body["games"][0]["status"]["state"] == "unknown"


@pytest.mark.asyncio
async def test_gateway_unknown_summary_not_stored(chain, monkeypatch):
    gw = live_gateway.for_sport("nfl")
    _espn_reader(monkeypatch, body=_game("g1", state="weird"))
    res = await gw.summary("g1")
    assert res.freshness == "fresh" and res.body["status"]["state"] == "unknown"
    assert live_gateway.last_good_size() == 0


@pytest.mark.asyncio
async def test_gateway_mlb_post_without_final_stays_post_in_body(chain, monkeypatch):
    gw = live_gateway.for_sport("mlb")
    _espn_reader(monkeypatch, mod=_mlb, body=_board(_game("m1", state="post")))
    board = await gw.scoreboard()
    assert board.body["games"][0]["status"]["state"] == "post"  # internal unknown, body keeps post
    summ = _game("m1", state="post", statusName="STATUS_POSTPONED")
    _espn_reader(monkeypatch, mod=_mlb, body=summ)
    res = await gw.summary("m1")
    assert res.body["status"]["state"] == "post"
    assert live_gateway.last_good_size() == 1  # only the scoreboard; summary internal unknown
    final = _game("m2", state="post", statusName="STATUS_FINAL")
    _espn_reader(monkeypatch, mod=_mlb, body=final)
    await gw.summary("m2")
    assert live_gateway.last_good_size() == 2


def test_gateway_apply_provenance_sets_only_provenance_headers():
    from fastapi import Response
    resp = Response()
    live_gateway.apply_provenance(resp, live_gateway.LiveResult({}, "espn", "stale"))
    assert resp.headers["x-live-source"] == "espn" and resp.headers["x-live-freshness"] == "stale"
    assert resp.headers["x-live-unmapped"] == "0"  # Phase 31 adds the third provenance header
    assert len([k for k in resp.headers if k.startswith("x-")]) == 3


# ----------------------------------------------------------------------------- route level (29-06)

def _route_clean():
    import main
    for name in ("scoreboard_cache", "game_cache", "nba_scoreboard_cache", "nba_game_cache",
                 "mlb_scoreboard_cache", "mlb_game_cache"):
        getattr(main, name).clear()


def _rgame(gid, home=1):
    t = {"id": "1", "name": "T", "abbreviation": "T", "score": home}
    return {"id": gid, "name": "n", "shortName": "s", "homeTeam": t, "awayTeam": t,
            "status": {"state": "in", "detail": "d", "description": "d", "period": 1, "clock": "1"},
            "isLive": True, "startTime": "x"}


def _rboard(gid="f1"):
    return {"games": [_rgame(gid)], "lastUpdated": "n", "week": 1, "season": 2026, "is_stale": False}


def _rdetail(gid="f1"):
    g = _rgame(gid)
    g.pop("isLive")
    return {**g, "lastUpdated": "n", "is_stale": False}


@pytest.mark.parametrize("path,mod", [
    ("/games", _nfl), ("/nba/games/401", __import__("src.data.nba", fromlist=["x"])),
    ("/mlb/games/401", _mlb),
])
def test_route_order_espn_then_fake_then_stale_then_503(chain, monkeypatch, path, mod):
    from fastapi.testclient import TestClient
    import main
    _route_clean()
    client = TestClient(main.app)
    is_board = path.endswith("/games")
    chain.body = _rboard("f1") if is_board else _rdetail("f1")

    espn_err = _status_error(403)
    _espn_reader(monkeypatch, mod=mod, error=espn_err)
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["x-live-source"] == "fakeprov"
    assert r.headers["x-live-freshness"] == "fresh"

    _route_clean()
    chain.error = ProviderTransientError("down")
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["x-live-source"] == "fakeprov"
    assert r.headers["x-live-freshness"] == "stale"
    assert r.headers["cache-control"] == "no-store"

    _route_clean()
    live_gateway.reset_last_good()
    r = client.get(path)
    assert r.status_code == 503
    assert r.json()["code"] == "UPSTREAM_UNAVAILABLE"
    assert r.headers["retry-after"] == "60"
    assert "x-live-source" not in r.headers


def test_route_switch_off_403_without_copy_is_503_and_reader_stale_is_200(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(_settings, "live_fallback_enabled", False)
    _route_clean()
    client = TestClient(main.app)
    _espn_reader(monkeypatch, error=_status_error(403))
    assert client.get("/games").status_code == 503
    stale = _rboard("s1")
    stale["is_stale"] = True
    _espn_reader(monkeypatch, body=stale)
    r = client.get("/games")
    assert r.status_code == 200
    assert r.headers["x-live-source"] == "espn"
    assert r.headers["x-live-freshness"] == "stale"
    _route_clean()
