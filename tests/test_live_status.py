from src.core.live_status import ScoreGuard, internal_state, is_live, normalise_state


def test_state_normalise():
    for s in ("pre", "in", "post"):
        assert normalise_state(s) == s
    for bad in ("weird", "", None, 3):
        assert normalise_state(bad) == "unknown"


def test_state_is_live():
    assert is_live("in")
    assert not is_live("unknown")
    assert not is_live("post")


def test_state_internal_mlb():
    assert internal_state("mlb", "post", status_name="STATUS_FINAL") == "post"
    assert internal_state("mlb", "post", status_name="STATUS_POSTPONED") == "unknown"
    assert internal_state("mlb", "post", status_name=None) == "unknown"
    assert internal_state("nfl", "post") == "post"
    assert internal_state("nba", "post") == "post"
    assert internal_state("mlb", "weird") == "unknown"
    assert normalise_state("post") == "post"


def _g(h, a=0):
    return {"homeTeam": {"score": h}, "awayTeam": {"score": a}}


def test_guard_holds_decrease():
    g = ScoreGuard()
    assert g.apply("nfl", "1", _g(21))["homeTeam"]["score"] == 21
    assert g.apply("nfl", "1", _g(17))["homeTeam"]["score"] == 21
    assert g.apply("nfl", "1", _g(24))["homeTeam"]["score"] == 24
    assert g.apply("nfl", "1", _g(20))["homeTeam"]["score"] == 24


def test_guard_independent_keys():
    g = ScoreGuard()
    g.apply("nfl", "1", _g(21, 14))
    out = g.apply("nfl", "1", _g(21, 10))
    assert out["awayTeam"]["score"] == 14
    assert g.apply("nfl", "2", _g(3))["homeTeam"]["score"] == 3
    assert g.apply("nba", "1", _g(3))["homeTeam"]["score"] == 3


def test_guard_ignores_bad_scores():
    g = ScoreGuard()
    g.apply("nfl", "1", _g(21))
    assert g.apply("nfl", "1", _g(None))["homeTeam"]["score"] is None
    assert g.apply("nfl", "1", _g("x"))["homeTeam"]["score"] == "x"
    assert g.apply("nfl", "1", _g(True))["homeTeam"]["score"] is True
    assert g.apply("nfl", "1", _g(5))["homeTeam"]["score"] == 21


def test_guard_bounded_lru():
    g = ScoreGuard(maxsize=3)
    for i in range(4):
        g.apply("nfl", str(i), {"homeTeam": {"score": 10}})
        assert len(g) <= 3
    # key 0 evicted: a lower score is now first sight, unaltered
    assert g.apply("nfl", "0", {"homeTeam": {"score": 1}})["homeTeam"]["score"] == 1


def test_guard_in_place_and_tolerant():
    g = ScoreGuard()
    game = {"id": "x"}
    assert g.apply("nfl", "x", game) is game
    game2 = {"homeTeam": None, "awayTeam": {"score": 2}}
    assert g.apply("nfl", "y", game2) is game2


# ---------------------------------------------------------------- SSE agreement (Phase 29-07)
import asyncio
import copy
import json

import main
from src.config.settings import settings
from src.data import live_gateway
import src.data.nfl as _nfl


def _sse_team(score):
    return {"id": "1", "name": "T", "abbreviation": "T", "score": score}


def _sse_board(score, state="in"):
    g = {"id": "401", "name": "A at B", "shortName": "A@B", "homeTeam": _sse_team(score),
         "awayTeam": _sse_team(0),
         "status": {"state": state, "detail": "d", "description": "d", "period": 1, "clock": "1:00"},
         "isLive": state == "in", "startTime": "2026-01-01T00:00Z"}
    return {"games": [g], "lastUpdated": "now", "week": 1, "season": 2026, "is_stale": False}


def _sse_prime(monkeypatch, bodies, switch):
    monkeypatch.setattr(settings, "live_fallback_enabled", switch)
    monkeypatch.setattr(main, "SSE_POLL_INTERVAL_SECONDS", 0)
    live_gateway.reset_last_good()
    from src.core import live_status as ls
    ls.score_guard.reset()
    items = list(bodies)

    async def sb(*a, **kw):
        return copy.deepcopy(items.pop(0) if len(items) > 1 else items[0])
    monkeypatch.setattr(_nfl, "get_scoreboard", sb)


async def _sse_collect(n):
    """Collect up to n events, or whatever arrives within 0.3s (dedupe can suppress events)."""
    agen = main._sse_scoreboard_stream(main._GatewaySSESource("nfl"))
    out = []

    async def run():
        async for ev in agen:
            out.append(ev)
            if len(out) >= n:
                return
    try:
        await asyncio.wait_for(run(), 0.3)
    except asyncio.TimeoutError:
        pass
    await agen.aclose()
    return out


def _sse_home(ev):
    return json.loads(ev["data"])["games"][0]["homeTeam"]["score"]


def test_sse_guard_agreement_switch_on(monkeypatch):
    _sse_prime(monkeypatch, [_sse_board(21), _sse_board(17), _sse_board(24)], True)
    events = [e for e in asyncio.run(_sse_collect(4)) if e["event"] == "scoreboard"]
    assert [_sse_home(e) for e in events] == [21, 24]  # 17 is held at 21 (dedupe, no event)


def test_sse_unknown_state_switch_on(monkeypatch):
    _sse_prime(monkeypatch, [_sse_board(21, "weird"), _sse_board(17, "weird")], True)
    events = [e for e in asyncio.run(_sse_collect(2)) if e["event"] == "scoreboard"]
    g = json.loads(events[0]["data"])["games"][0]
    assert g["status"]["state"] == "unknown" and g["isLive"] is False and g["homeTeam"]["score"] == 21
    assert len(events) == 1  # second poll guarded to 21, identical snapshot


def test_sse_switch_off_passthrough(monkeypatch):
    _sse_prime(monkeypatch, [_sse_board(21, "weird"), _sse_board(17, "weird")], False)
    events = asyncio.run(_sse_collect(2))
    assert [e["event"] for e in events] == ["scoreboard", "scoreboard"]
    g = json.loads(events[1]["data"])["games"][0]
    assert g["status"]["state"] == "weird" and g["homeTeam"]["score"] == 17
