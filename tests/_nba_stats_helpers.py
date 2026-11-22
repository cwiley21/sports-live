"""Shared offline helpers for the stats.nba.com tests (MockTransport only, no network)."""
import asyncio
import json
from pathlib import Path

import httpx

from src.providers.stats_nba import http

FIXTURES = Path(__file__).parent / "fixtures" / "stats_nba" / "synthetic"


class FakeClock:
    """A monotonic clock and a sleep that advances it, so pacing tests run instantly."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def reset_http_state(monkeypatch, jitter: float = 0.0) -> FakeClock:
    """Fresh pacing history, a closed breaker, a fake clock and a fixed jitter."""
    clock = FakeClock()
    monkeypatch.setattr(http, "_monotonic", clock.monotonic)
    monkeypatch.setattr(http, "_sleep", clock.sleep)
    monkeypatch.setattr(http, "_uniform", lambda a, b: jitter)
    http.reset_state()
    return clock


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def resp(status: int = 200, **kw):
    """Handler that always answers with httpx.Response(status, **kw)."""
    return lambda request: httpx.Response(status, **kw)


def run_get(handler, endpoint="leaguedashteamstats", params=None, calls=None):
    """Run http.get_json against a MockTransport handler; record requests in `calls`."""
    seen = [] if calls is None else calls

    def wrapped(request):
        seen.append(request)
        return handler(request)

    async def go():
        async with mock_client(wrapped) as client:
            return await http.get_json(endpoint, params or {"Season": "2025-26"}, client=client)

    return asyncio.run(go())


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
