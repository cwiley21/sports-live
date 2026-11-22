"""Offline request-amplification benchmark; no provider calls or database access.

Run: uv run python -m scripts.benchmark_data
"""

import asyncio
import copy
import json
import statistics
from time import perf_counter
from unittest.mock import patch

import httpx

from src.core.resilience import CircuitBreaker
from src.core.upstream import http_pool
from src.data import odds
from src.data.scoreboards import raw_scoreboards


async def run(viewers):
    events = [{"id": str(i), "competitions": [{"competitors": [], "odds": [
        {"homeMoneyLine": -120, "awayMoneyLine": 100},
    ]}]} for i in range(viewers)]
    calls = 0
    original_client = httpx.AsyncClient

    async def handler(request):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)  # controlled fixture delay, not provider latency
        return httpx.Response(200, json={"events": copy.deepcopy(events)})

    def factory(**kwargs):
        return original_client(transport=httpx.MockTransport(handler), **kwargs)

    for cache in (odds._espn_odds_cache, raw_scoreboards):
        cache._fresh.clear()
        cache._last_known.clear()
    timings = []

    async def lookup(i):
        start = perf_counter()
        result = await odds.fetch_espn_game_odds(str(i), "nba")
        assert result["home_ml_odds"] == -120
        timings.append(1000 * (perf_counter() - start))

    with patch("httpx.AsyncClient", factory), patch.object(odds, "espn_circuit_breaker", CircuitBreaker("fixture", 5, 60)):
        async with http_pool():
            await asyncio.gather(*(lookup(i) for i in range(viewers)))
            cold_calls = calls
            await asyncio.gather(*(lookup(i) for i in range(viewers)))
    ordered = sorted(timings)
    return {"lookups_per_round": viewers, "cold_upstream_requests": cold_calls,
            "warm_upstream_requests": calls - cold_calls,
            "fixture_p50_ms": round(statistics.median(timings), 2),
            "fixture_p95_ms": round(ordered[min(len(ordered) - 1, int(len(ordered) * .95))], 2)}


async def main():
    print(json.dumps({"fixture_delay_ms": 10, "provider_latency_measured": False,
                      "results": [await run(n) for n in (1, 10, 50)]}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
