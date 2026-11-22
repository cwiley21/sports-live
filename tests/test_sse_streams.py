import json

import pytest

import main


def _game(state="in", home=0, ts="t"):
    return {
        "id": "1",
        "homeTeam": {"id": "1", "name": "H", "abbreviation": "H", "score": home, "logo": None},
        "awayTeam": {"id": "2", "name": "A", "abbreviation": "A", "score": 0, "logo": None},
        "status": {"state": state, "detail": "", "description": "", "period": 1, "clock": "1:00"},
        "drives": [], "leaders": [], "scoringPlays": [],
        "lastUpdated": ts,
    }


class FakeSource:
    def __init__(self, items):
        self.items = list(items)
        self.calls = 0

    async def _next(self):
        self.calls += 1
        item = self.items.pop(0) if len(self.items) > 1 else self.items[0]
        if isinstance(item, Exception):
            raise item
        return item

    async def get_game_summary(self, game_id):
        return await self._next()

    async def get_scoreboard(self):
        return await self._next()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(main, "SSE_POLL_INTERVAL_SECONDS", 0)


async def _take(agen, n):
    out = []
    async for ev in agen:
        out.append(ev)
        if len(out) >= n:
            break
    await agen.aclose()
    return out


async def test_game_stream_dedupes_and_ends_on_post():
    src = FakeSource([_game("in", 0, "t1"), _game("in", 0, "t2"), _game("in", 7, "t3"), _game("post", 7, "t4")])
    events = [e async for e in main._sse_game_stream(src, "1")]
    names = [e["event"] for e in events]
    # t1 first update; t2 identical (only lastUpdated differs) -> no event; t3 score change; post -> update + end
    assert names == ["update", "update", "update", "end"]
    assert json.loads(events[0]["data"])["homeTeam"]["score"] == 0
    assert json.loads(events[1]["data"])["homeTeam"]["score"] == 7


async def test_game_stream_upstream_error_not_named_error():
    src = FakeSource([RuntimeError("boom"), _game("post")])
    events = [e async for e in main._sse_game_stream(src, "1")]
    names = [e["event"] for e in events]
    assert names[0] == "upstream_error"
    assert "error" not in names
    assert names[-2:] == ["update", "end"]


async def test_scoreboard_stream_only_on_change():
    sb = lambda score, ts: {"games": [], "lastUpdated": ts, "week": score, "season": 2025}
    src = FakeSource([sb(1, "a"), sb(1, "b"), sb(2, "c")])
    agen = main._sse_scoreboard_stream(src)
    events = await _take(agen, 2)
    assert [e["event"] for e in events] == ["scoreboard", "scoreboard"]
    assert json.loads(events[1]["data"])["week"] == 2
    assert src.calls >= 3


async def test_scoreboard_stream_error_event_name():
    src = FakeSource([RuntimeError("x"), {"games": [], "lastUpdated": "a", "week": 1, "season": 2025}])
    events = await _take(main._sse_scoreboard_stream(src), 2)
    assert [e["event"] for e in events] == ["upstream_error", "scoreboard"]


def test_single_cache_middleware():
    src = open(main.__file__, encoding="utf-8").read()
    assert src.count("def add_cache_headers") == 1
