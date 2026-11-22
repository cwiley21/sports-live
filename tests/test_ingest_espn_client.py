import asyncio

import httpx
import pytest

from src.core.resilience import RetryPolicy, espn_circuit_breaker
from src.ingest import espn_client as ec
from src.ingest.espn_client import EspnIngestClient, IngestFetchError


@pytest.fixture(autouse=True)
def _isolate(monkeypatch):
    # Fast retries, fresh breaker + caches, fake clock/sleep for the limiter.
    monkeypatch.setattr(ec, "_policy", lambda: RetryPolicy(max_retries=2, base_delay=0.0, timeout=1.0))
    ec.ingest_circuit_breaker.record_success()
    ec._league_team_ids_cache.clear()
    state = {"now": 100.0, "sleeps": []}

    async def fake_sleep(s):
        state["sleeps"].append(s)
        state["now"] += s

    monkeypatch.setattr(ec, "_clock", lambda: state["now"])
    monkeypatch.setattr(ec, "_sleep", fake_sleep)
    monkeypatch.setattr(ec, "_limiter", ec._RateLimiter(1000.0))
    yield state
    ec.ingest_circuit_breaker.record_success()


def _client(handler, rps=None):
    return EspnIngestClient(rps=rps, transport=httpx.MockTransport(handler))


def test_limiter_spaces_calls(_isolate):
    async def run():
        async with _client(lambda r: httpx.Response(200, json={}), rps=20) as c:
            for _ in range(5):
                await c.get_summary("nfl", "1")

    asyncio.run(run())
    sleeps = _isolate["sleeps"]
    assert len(sleeps) == 4
    assert all(abs(s - 0.05) < 1e-6 for s in sleeps)


def test_shared_limiter_across_clients(_isolate, monkeypatch):
    monkeypatch.setattr(ec, "_limiter", ec._RateLimiter(10))

    async def run():
        async with _client(lambda r: httpx.Response(200, json={})) as a, _client(
            lambda r: httpx.Response(200, json={})
        ) as b:
            await asyncio.gather(
                a.get_summary("nfl", "1"), b.get_summary("nfl", "2"),
                a.get_summary("nfl", "3"), b.get_summary("nfl", "4"),
            )

    asyncio.run(run())
    sleeps = _isolate["sleeps"]
    assert len(sleeps) == 3
    assert sum(sleeps) == pytest.approx(0.3)


def test_nfl_week_ids_and_404(_isolate):
    def handler(req):
        if "/weeks/19/" in req.url.path:
            return httpx.Response(404)
        return httpx.Response(200, json={"items": [
            {"$ref": "http://x/v2/sports/football/leagues/nfl/events/401?lang=en"},
            {"$ref": "http://x/v2/sports/football/leagues/nfl/events/402?lang=en"},
        ]})

    async def run():
        async with _client(handler) as c:
            return await c.list_nfl_week_event_ids(2025, 2, 1), await c.list_nfl_week_event_ids(2025, 2, 19)

    ids, empty = asyncio.run(run())
    assert ids == ["401", "402"]
    assert empty == []


def test_league_team_ids_cached_and_scoreboard_dates(_isolate):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/teams"):
            return httpx.Response(200, json={"sports": [{"leagues": [{"teams": [
                {"team": {"id": "1", "abbreviation": "ATL", "displayName": "Falcons"}},
                {"team": {"id": "2", "abbreviation": "BUF", "displayName": "Bills"}},
            ]}]}]})
        return httpx.Response(200, json={"events": [
            {"id": "9", "date": "2025-09-07T17:00Z", "status": {"type": {"state": "post"}}},
            {"id": "10", "status": {"type": {"state": "pre"}}},
        ]})

    async def run():
        async with _client(handler) as c:
            a = await c.league_team_ids("nfl")
            b = await c.league_team_ids("nfl")
            sb = await c.list_nfl_week_scoreboard(2025, 2, 1)
            return a, b, sb

    a, b, sb = asyncio.run(run())
    assert a == {"1", "2"} and b == a
    assert sum(p.endswith("/teams") for p in calls) == 1
    assert [e["id"] for e in sb] == ["9"]
    assert sb[0]["state"] == "post" and sb[0]["date"]


def test_nba_pagination_dedupes(_isolate):
    def handler(req):
        page = int(req.url.params["page"])
        refs = {1: ["1", "2", "3"], 2: ["3", "4"]}[page]
        return httpx.Response(200, json={
            "pageIndex": page, "pageCount": 2,
            "items": [{"$ref": f"http://x/events/{i}?lang=en"} for i in refs],
        })

    async def run():
        async with _client(handler) as c:
            return await c.list_nba_event_ids(2025, 2)

    assert asyncio.run(run()) == ["1", "2", "3", "4"]


def test_retry_5xx_then_ok_and_404_no_retry(_isolate):
    seq = {"n": 0}

    def flaky(req):
        seq["n"] += 1
        return httpx.Response(503) if seq["n"] == 1 else httpx.Response(200, json={"ok": 1})

    async def run_ok():
        async with _client(flaky) as c:
            return await c.get_summary("nba", "5")

    assert asyncio.run(run_ok()) == {"ok": 1}
    assert seq["n"] == 2

    count = {"n": 0}

    def notfound(req):
        count["n"] += 1
        return httpx.Response(404)

    async def run_404():
        async with _client(notfound) as c:
            await c.get_summary("nba", "5")

    with pytest.raises(IngestFetchError) as ei:
        asyncio.run(run_404())
    assert ei.value.status == 404
    assert count["n"] == 1


def test_ingest_breaker_isolated_from_live_breaker(_isolate):
    async def run():
        async with _client(lambda r: httpx.Response(500)) as c:
            for _ in range(5):
                with pytest.raises(IngestFetchError):
                    await c.get_summary("nfl", "1")

    asyncio.run(run())
    assert ec.ingest_circuit_breaker.is_open()
    assert not espn_circuit_breaker.is_open()

    async def after():
        async with _client(lambda r: httpx.Response(200, json={})) as c:
            await c.get_summary("nfl", "1")

    with pytest.raises(IngestFetchError):
        asyncio.run(after())


def test_get_summary_json(_isolate):
    async def run():
        async with _client(lambda r: httpx.Response(200, json={"header": {"id": "7"}})) as c:
            return await c.get_summary("nfl", "7")

    assert asyncio.run(run()) == {"header": {"id": "7"}}
