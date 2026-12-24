"""Performance-path tests: pooled connections, shared reads, SSE sharing, refresh behaviour.

No real network: every client is an httpx.MockTransport (the autouse conftest guard also blocks
real transports).
"""

import asyncio
import copy

import httpx
import pytest

from src.core import upstream
from src.core.resilience import FreshOrStaleCache
from src.data import odds
from tests.test_espn_game_data import SCOREBOARD_OK


def _mock_clients(monkeypatch, handler):
    original = httpx.AsyncClient
    created = []

    def factory(**kwargs):
        client = original(transport=httpx.MockTransport(handler), **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr(upstream.httpx, "AsyncClient", factory)
    return created


async def test_http_pool_reuses_connections_and_preserves_per_request_timeouts(monkeypatch):
    timeouts = []

    async def handler(request):
        timeouts.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={})

    created = _mock_clients(monkeypatch, handler)
    async with upstream.http_pool():
        for timeout in (1.0, 5.0):
            async with upstream.upstream_client(timeout=timeout) as client:
                await client.get("https://example.test/data")
        assert len(created) == 1
        assert not created[0].is_closed
    assert created[0].is_closed
    assert timeouts == [1.0, 5.0]


async def test_providers_get_separate_bounded_pools(monkeypatch):
    created = _mock_clients(monkeypatch, lambda request: httpx.Response(200, json={}))
    async with upstream.http_pool():
        async with upstream.upstream_client(provider="espn") as espn:
            await espn.get("https://example.test/a")
        async with upstream.upstream_client(provider="odds_api") as odds:
            await odds.get("https://example.test/b")
        async with upstream.upstream_client(provider="espn") as espn_again:
            assert espn_again.client is espn.client
        assert espn.client is not odds.client
        assert len(created) == 2
    assert all(client.is_closed for client in created)


async def test_standalone_callers_work_without_an_application_pool(monkeypatch):
    created = _mock_clients(monkeypatch, lambda request: httpx.Response(200, json={"ok": True}))
    async with upstream.upstream_client() as client:
        assert (await client.get("https://example.test/x")).json() == {"ok": True}
    assert len(created) == 1 and created[0].is_closed


async def test_http_pool_cannot_be_nested():
    async with upstream.http_pool():
        with pytest.raises(RuntimeError):
            async with upstream.http_pool():
                pass
    async with upstream.http_pool():  # reusable once closed
        pass


def test_application_lifespan_opens_and_closes_the_pool(monkeypatch):
    from fastapi.testclient import TestClient
    import main

    monkeypatch.setattr(main.settings, "ingest_jobs_enabled", False)  # no ingest jobs in tests
    assert upstream._clients is None
    with TestClient(main.app):
        assert upstream._clients is not None
    assert upstream._clients is None


async def test_shared_waiter_cancellation_does_not_cancel_fetch():
    started, finish = asyncio.Event(), asyncio.Event()
    calls = 0

    @upstream.coalesce
    async def fetch():
        nonlocal calls
        calls += 1
        started.set()
        await finish.wait()
        return {"values": []}

    first = asyncio.create_task(fetch())
    await started.wait()
    second = asyncio.create_task(fetch())
    await asyncio.sleep(0)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    finish.set()
    assert await second == {"values": []}
    assert calls == 1


async def test_shared_errors_are_not_cached_and_results_are_isolated():
    calls = 0

    @upstream.coalesce
    async def fetch():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        if calls == 1:
            raise ValueError("transient")
        return {"items": []}

    failures = await asyncio.gather(fetch(), fetch(), return_exceptions=True)
    assert all(isinstance(result, ValueError) for result in failures)
    assert calls == 1
    a, b = await asyncio.gather(fetch(), fetch())
    a["items"].append(1)
    assert b == {"items": []}
    assert calls == 2
    assert not upstream._inflight


async def test_implicit_and_explicit_defaults_share_the_same_fetch():
    calls = 0

    @upstream.coalesce
    async def fetch(key, *, refresh=False):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return key

    assert await asyncio.gather(fetch("slate"), fetch(key="slate", refresh=False)) == ["slate", "slate"]
    assert calls == 1


@pytest.mark.parametrize("flag", ["require_fresh", "force_refresh"])
async def test_freshness_flags_never_join_another_callers_fetch(flag):
    calls = 0
    release = asyncio.Event()

    @upstream.coalesce
    async def fetch(key, *, require_fresh=False, force_refresh=False):
        nonlocal calls
        calls += 1
        await release.wait()
        return calls

    ordinary = asyncio.create_task(fetch("k"))
    await asyncio.sleep(0)
    flagged = asyncio.create_task(fetch("k", **{flag: True}))
    await asyncio.sleep(0)
    assert calls == 2
    release.set()
    await asyncio.gather(ordinary, flagged)


async def test_http_pool_shutdown_cancels_inflight_shared_fetches():
    started = asyncio.Event()

    @upstream.coalesce
    async def fetch():
        started.set()
        await asyncio.Event().wait()

    async with upstream.http_pool():
        waiter = asyncio.create_task(fetch())
        await started.wait()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert not upstream._inflight


def test_last_known_cache_is_bounded_and_stale_copy_is_isolated():
    cache = FreshOrStaleCache(ttl_seconds=0, maxsize=2)
    for key in ("a", "b", "c"):
        cache.store(key, {"items": []})
    assert cache.get_stale("a") is None
    assert len(cache._fresh) == len(cache._last_known) == 2
    stale = cache.get_stale("b")
    stale["items"].append(1)
    assert cache.get_stale("b") == {"items": [], "is_stale": True}


@pytest.mark.parametrize("viewers", [1, 10, 50])
async def test_odds_slate_uses_one_upstream_scoreboard(monkeypatch, viewers):
    scoreboard = copy.deepcopy(SCOREBOARD_OK)
    event = scoreboard["events"][0]
    event["competitions"][0]["odds"] = [{"homeMoneyLine": -120, "awayMoneyLine": 100}]
    scoreboard["events"] = [dict(copy.deepcopy(event), id=str(i)) for i in range(viewers)]
    odds._espn_odds_cache._fresh.clear()
    calls = 0

    async def handler(request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return httpx.Response(200, json=scoreboard)

    _mock_clients(monkeypatch, handler)
    results = await asyncio.gather(*(odds.fetch_espn_game_odds(str(i), "nfl") for i in range(viewers)))
    assert all(result["home_ml_odds"] == -120 for result in results)
    assert calls == 1


async def test_scoreboard_and_odds_share_one_validated_payload(monkeypatch):
    from src.data import nfl
    scoreboard = copy.deepcopy(SCOREBOARD_OK)
    scoreboard["events"][0]["competitions"][0]["odds"] = [{"homeMoneyLine": -120, "awayMoneyLine": 100}]
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=scoreboard)

    _mock_clients(monkeypatch, handler)
    nfl._scoreboard_cache._fresh.clear()
    odds._espn_odds_cache._fresh.clear()
    games = await nfl.get_scoreboard()
    games["games"].clear()  # mutating one reader's copy leaves the shared payload intact
    result = await odds.fetch_espn_game_odds("1", "nfl")
    assert result["home_ml_odds"] == -120
    assert calls == 1


async def test_odds_api_bulk_payload_is_fetched_once_per_league(monkeypatch):
    from src.config import settings
    monkeypatch.setattr(settings, "odds_api_key", "test-key")
    from tests.test_odds_data import GOOD_EVENTS
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=GOOD_EVENTS)

    _mock_clients(monkeypatch, handler)
    odds._odds_api_cache._fresh.clear()
    first = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    second = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", start_time="2030-01-01T00:00:00Z")
    assert first is not None
    assert calls == 1  # second matchup key reused the league payload
    assert second is None or second["home_ml_odds"] == first["home_ml_odds"]


# ---------- shared SSE producers ----------

from src.core.streams import SharedStreams  # noqa: E402


async def test_stream_viewers_share_producer_and_last_disconnect_cleans_up():
    hub = SharedStreams()
    release = asyncio.Event()
    calls, closed = 0, False

    async def source():
        nonlocal calls, closed
        calls += 1
        try:
            yield {"event": "update", "data": "first"}
            await release.wait()
            yield {"event": "end", "data": "{}"}
        finally:
            closed = True

    first = hub.subscribe("game", source)
    second = hub.subscribe("game", source)
    assert await anext(first) == await anext(second)
    assert calls == 1
    await first.aclose()
    assert not closed
    await second.aclose()
    assert closed
    assert not hub.active


async def test_stream_terminal_event_reaches_all_viewers():
    hub = SharedStreams()
    release = asyncio.Event()

    async def source():
        yield {"event": "update", "data": "first"}
        await release.wait()
        yield {"event": "end", "data": "{}"}

    streams = [hub.subscribe("game", source) for _ in range(3)]
    await asyncio.gather(*(anext(stream) for stream in streams))
    release.set()
    assert all(event["event"] == "end" for event in await asyncio.gather(*(anext(stream) for stream in streams)))
    for stream in streams:
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    assert not hub.active


async def test_late_viewer_gets_snapshot_replay_but_never_a_replayed_error():
    hub = SharedStreams()
    release = asyncio.Event()

    async def source():
        yield {"event": "update", "data": "snap"}
        yield {"event": "upstream_error", "data": "boom"}
        await release.wait()

    first = hub.subscribe("k", source)
    assert (await anext(first))["data"] == "snap"
    assert (await anext(first))["event"] == "upstream_error"
    late = hub.subscribe("k", source)
    assert (await anext(late))["data"] == "snap"  # replay of the latest snapshot, not the error
    await first.aclose()
    await late.aclose()
    assert not hub.active


async def test_slow_viewer_queue_is_bounded_and_keeps_newest_events():
    hub = SharedStreams()
    done = asyncio.Event()

    async def source():
        for i in range(20):
            yield {"event": "update", "data": str(i)}
        done.set()
        await asyncio.Event().wait()

    viewer = hub.subscribe("k", source)
    first = asyncio.create_task(anext(viewer))
    await done.wait()
    await first
    state = next(iter(hub.active.values()))
    assert all(queue.qsize() <= 4 for queue in state["queues"])
    drained = [(await anext(viewer))["data"] for _ in range(3)]
    assert drained[-1] == "19"
    await viewer.aclose()


async def test_hub_close_cancels_producers_and_ends_viewers():
    hub = SharedStreams()
    stopped = False

    async def source():
        nonlocal stopped
        try:
            yield {"event": "update", "data": "x"}
            await asyncio.Event().wait()
        finally:
            stopped = True

    viewer = hub.subscribe("k", source)
    await anext(viewer)
    await hub.close()
    assert stopped
    with pytest.raises(StopAsyncIteration):
        await anext(viewer)
    assert not hub.active


def test_game_stream_route_shares_one_poll_loop_and_keeps_event_names(monkeypatch):
    import json
    from fastapi.testclient import TestClient
    import main
    from tests.test_sse_streams import _game

    calls = 0

    async def fake_summary(game_id, **kwargs):
        nonlocal calls
        calls += 1
        return _game("post", 3)

    monkeypatch.setattr(main.data, "get_game_summary", fake_summary)
    monkeypatch.setattr(main.settings, "ingest_jobs_enabled", False)
    with TestClient(main.app) as client:
        with client.stream("GET", "/games/1/stream") as response:
            body = response.read().decode()
    assert "event: update" in body and "event: end" in body
    assert json.loads(body.split("data: ")[1].splitlines()[0])["homeTeam"]["score"] == 3
    assert calls == 1
    assert not main.stream_hub.active


# ---------- slower previous-game leader enrichment ----------

async def test_memoize_caches_success_is_bounded_and_isolated_but_never_errors():
    calls = 0

    @upstream.memoize(ttl_seconds=300, maxsize=2)
    async def leaders(team):
        nonlocal calls
        calls += 1
        if team == "bad":
            raise ValueError("down")
        return [{"team": team}]

    first = await leaders("a")
    first.append("mutated")
    assert await leaders("a") == [{"team": "a"}]
    assert calls == 1
    for _ in range(2):
        with pytest.raises(ValueError):
            await leaders("bad")
    assert calls == 3  # errors are retried, never cached
    await leaders("b")
    await leaders("c")
    assert len(leaders.cache) <= 2
    assert leaders.cache.ttl == 300


@pytest.mark.parametrize("module_name", ["nfl", "nba"])
async def test_previous_game_leaders_are_cached_but_settlement_reads_bypass_the_cache(monkeypatch, module_name):
    import importlib
    mod = importlib.import_module(f"src.data.{module_name}")
    calls = 0

    @upstream.memoize(ttl_seconds=300, maxsize=256)
    async def counted(team_id, team_abbr, game_date):
        nonlocal calls
        calls += 1
        return [{"team": team_abbr}]

    monkeypatch.setattr(mod, "_get_previous_game_leaders", counted)
    competitors = [
        {"team": {"id": "1", "displayName": "Home", "abbreviation": "HOM"}, "homeAway": "home", "score": "0"},
        {"team": {"id": "2", "displayName": "Away", "abbreviation": "AWY"}, "homeAway": "away", "score": "0"},
    ]
    payload = {"header": {"competitions": [{"date": "d", "competitors": competitors,
                                            "status": {"type": {"state": "pre"}}}]}}
    _mock_clients(monkeypatch, lambda request: httpx.Response(200, json=payload))
    mod._pregame_summary_cache._fresh.clear()
    await mod.get_game_summary("g1")
    assert calls == 2  # home + away
    mod._pregame_summary_cache._fresh.clear()
    await mod.get_game_summary("g1")
    assert calls == 2  # served from the five-minute memo
    await mod.get_game_summary("g1", require_fresh=True)
    assert calls == 4  # settlement read ran its own uncached lookups
    assert len(counted.cache) == 2  # ...and did not populate the memo


# ---------- explicit odds refresh ----------

async def test_explicit_odds_refresh_bypasses_both_caches_and_fails_closed(monkeypatch):
    from src.config import settings
    from src.core.resilience import CircuitBreaker
    from tests.test_odds_data import GOOD_EVENTS
    monkeypatch.setattr(settings, "odds_api_key", "test-key")
    monkeypatch.setattr(odds, "odds_circuit_breaker", CircuitBreaker("refresh_test", 50, 60))
    state = {"calls": 0, "status": 200, "price": -150}

    def handler(request):
        state["calls"] += 1
        if state["status"] != 200:
            return httpx.Response(state["status"])
        events = copy.deepcopy(GOOD_EVENTS)
        events[0]["bookmakers"][0]["markets"][0]["outcomes"][0]["price"] = state["price"]
        return httpx.Response(200, json=events)

    _mock_clients(monkeypatch, handler)
    odds._odds_api_cache._fresh.clear()
    first = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert first["home_ml_odds"] == -150
    cached = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert cached["home_ml_odds"] == -150 and state["calls"] == 1
    state["price"] = -200
    refreshed = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", force_refresh=True)
    assert refreshed["home_ml_odds"] == -200 and refreshed["is_stale"] is False
    assert state["calls"] == 2
    state["status"] = 401  # 4xx is never retried
    with pytest.raises(httpx.HTTPStatusError):
        await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl", force_refresh=True)
    # an ordinary read after a failed refresh still degrades gracefully to the last-known copy
    odds._odds_api_cache._fresh.clear()
    odds._league_odds_cache._fresh.clear()
    fallback = await odds.fetch_game_odds("Buffalo Bills", "Kansas City Chiefs", "nfl")
    assert fallback["is_stale"] is True


def _refresh_client(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    monkeypatch.setattr(main.settings, "ingest_jobs_enabled", False)
    return main, TestClient(main.app)


async def test_espn_odds_refresh_bypasses_both_espn_cache_tiers_and_fails_closed(monkeypatch):
    scoreboard = copy.deepcopy(SCOREBOARD_OK)
    scoreboard["events"][0]["id"] = "refresh-game"
    item = {"homeMoneyLine": -120, "awayMoneyLine": 100}
    scoreboard["events"][0]["competitions"][0]["odds"] = [item]
    state = {"calls": 0, "failing": False}

    def handler(request):
        state["calls"] += 1
        return httpx.Response(401) if state["failing"] else httpx.Response(200, json=scoreboard)

    _mock_clients(monkeypatch, handler)
    first = await odds.fetch_espn_game_odds("refresh-game", "nfl")
    assert first["home_ml_odds"] == -120
    item["homeMoneyLine"] = -200
    assert (await odds.fetch_espn_game_odds("refresh-game", "nfl"))["home_ml_odds"] == -120  # cached
    second = await odds.fetch_espn_game_odds("refresh-game", "nfl", force_refresh=True)
    assert second["home_ml_odds"] == -200 and state["calls"] == 2
    state["failing"] = True
    with pytest.raises(httpx.HTTPStatusError):
        await odds.fetch_espn_game_odds("refresh-game", "nfl", force_refresh=True)


def test_nba_refresh_route_forces_refresh_and_returns_503_on_failure(monkeypatch):
    main, client = _refresh_client(monkeypatch)
    seen = []

    async def failing(game_id, sport, **kw):
        seen.append(kw)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(main.odds_data, "fetch_espn_game_odds", failing)
    assert client.post("/nba/games/503001/odds/refresh").status_code == 503
    assert seen == [{"force_refresh": True}]


def test_nfl_refresh_route_forces_refresh_and_returns_503_on_failure(monkeypatch):
    # Phase 30 (plan 30-12): the NFL refresh writes the stored odds row via _refresh_game_odds,
    # like MLB. A game unknown to nflverse falls back to the ESPN summary for names and kickoff.
    main, client = _refresh_client(monkeypatch)

    async def fake_summary(game_id, **kw):
        return {"id": game_id, "homeTeam": {"name": "Home"}, "awayTeam": {"name": "Away"}, "startTime": None}

    seen = []

    async def failing(home, away, sport, **kw):
        seen.append(kw)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(main.data, "get_game_summary", fake_summary)
    monkeypatch.setattr(main.odds_data, "fetch_game_odds", failing)
    assert client.post("/games/503001/odds/refresh").status_code == 503
    assert seen == [{"start_time": None, "force_refresh": True}]


def test_mlb_refresh_route_returns_503_and_saves_nothing_when_upstream_fails(monkeypatch):
    main, client = _refresh_client(monkeypatch)

    async def fake_summary(game_id, **kw):
        return {"id": game_id, "homeTeam": {"name": "Home"}, "awayTeam": {"name": "Away"}, "startTime": None}

    seen = []

    async def failing(home, away, sport, **kw):
        seen.append(kw)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(main.mlb_data, "get_game_summary", fake_summary)
    monkeypatch.setattr(main.odds_data, "fetch_game_odds", failing)
    assert client.post("/mlb/games/503001/odds/refresh").status_code == 503
    assert seen == [{"start_time": None, "force_refresh": True}]
    from src.core.database import SessionLocal
    from src.models import GameOdds
    db = SessionLocal()
    try:
        assert db.query(GameOdds).filter(GameOdds.game_id == "503001").count() == 0
    finally:
        db.close()
