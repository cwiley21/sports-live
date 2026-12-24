"""CHAIN-04 route tests: provenance headers, CORS expose, stale no-store, LiveResult route caches."""
import copy

import pytest
from fastapi import Response
from fastapi.testclient import TestClient

import main
import src.data.mlb as mlb
import src.data.nba as nba
import src.data.nfl as nfl
from src.config.settings import settings
from src.core import live_status
from src.data import live_gateway

_SPORTS = [
    ("nfl", "", nfl, "scoreboard_cache", "game_cache"),
    ("nba", "/nba", nba, "nba_scoreboard_cache", "nba_game_cache"),
    ("mlb", "/mlb", mlb, "mlb_scoreboard_cache", "mlb_game_cache"),
]


def _team(score=0):
    return {"id": "1", "name": "T", "abbreviation": "T", "score": score}


def _game(gid="401", state="in", home=21, away=7):
    return {"id": gid, "name": "A at B", "shortName": "A@B", "homeTeam": _team(home), "awayTeam": _team(away),
            "status": {"state": state, "detail": "d", "description": "d", "period": 1, "clock": "1:00"},
            "isLive": state == "in", "startTime": "2026-01-01T00:00Z"}


def _board(*games):
    return {"games": list(games), "lastUpdated": "now", "week": 1, "season": 2026, "is_stale": False}


def _detail(gid="401", state="in", home=21, away=7):
    g = _game(gid, state, home, away)
    g.pop("isLive")
    return {**g, "lastUpdated": "now", "is_stale": False}


def _plays(gid="401"):
    return {"gameId": gid, "plays": [], "total": 0, "limit": 50, "offset": 0, "lastUpdated": "now"}


def _box(gid="401"):
    t = {"name": "T", "abbreviation": "T", "players": [], "stats": {}}
    return {"gameId": gid, "teams": [], "homeTeam": t, "awayTeam": t, "lastUpdated": "now"}


@pytest.fixture(autouse=True)
def _clean():
    def clear():
        for _, _, _, sb, gc in _SPORTS:
            getattr(main, sb).clear()
            getattr(main, gc).clear()
        live_gateway.reset_last_good()
        live_status.score_guard.reset()
    clear()
    yield
    clear()


def _patch_readers(monkeypatch, mod, board=None, detail=None, error=None, calls=None):
    def mk(name, body):
        async def fn(*a, **kw):
            if calls is not None:
                calls.append(name)
            if error is not None:
                raise error
            return copy.deepcopy(body)
        return fn
    monkeypatch.setattr(mod, "get_scoreboard", mk("sb", board or _board(_game())))
    monkeypatch.setattr(mod, "get_game_summary", mk("sum", detail or _detail()))
    monkeypatch.setattr(mod, "get_plays", mk("plays", _plays()))
    monkeypatch.setattr(mod, "get_boxscore", mk("box", _box()))


def test_cors_expose_headers_exact():
    origin = settings.get_cors_origins()[0]
    r = TestClient(main.app).get("/health", headers={"Origin": origin})
    exposed = {h.strip() for h in r.headers["access-control-expose-headers"].split(",")}
    assert exposed == {"Content-Disposition", "X-Live-Source", "X-Live-Freshness", "X-Live-Unmapped"}


def _stale_app_route(path, freshness):
    async def h():
        resp = Response(content="{}", media_type="application/json")
        resp.headers["X-Live-Freshness"] = freshness
        return resp
    main.app.add_api_route(path, h, methods=["GET"])
    return path


def test_stale_no_store_switch_on(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    p1 = _stale_app_route("/games/zz-stale-test/x1", "stale")
    p2 = _stale_app_route("/games/zz-fresh-test/x2", "fresh")
    c = TestClient(main.app)
    assert c.get(p1).headers["cache-control"] == "no-store"
    assert c.get(p2).headers["cache-control"] == f"public, max-age={settings.cache_ttl_game}"


def test_stale_cache_control_switch_off(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", False)
    p = _stale_app_route("/games/zz-stale-test/x3", "stale")
    assert TestClient(main.app).get(p).headers["cache-control"] == f"public, max-age={settings.cache_ttl_game}"


@pytest.mark.parametrize("switch", [True, False])
@pytest.mark.parametrize("sport,prefix,mod,sb,gc", _SPORTS)
def test_provenance_headers_on_all_live_routes(monkeypatch, switch, sport, prefix, mod, sb, gc):
    monkeypatch.setattr(settings, "live_fallback_enabled", switch)
    _patch_readers(monkeypatch, mod)
    if switch:
        # chain: patch the tagged executor so no real ESPN adapter is used
        async def tagged(sp, cap, reserve_budget=None, **kw):
            readers = {"live_scoreboard": mod.get_scoreboard, "game_summary": mod.get_game_summary,
                       "live_plays": mod.get_plays, "live_boxscore": mod.get_boxscore}
            fn = readers[cap]
            args = [kw["game_key"]] if "game_key" in kw else []
            extra = {k: kw[k] for k in ("limit", "offset") if k in kw}
            return "espn", await fn(*args, **extra)
        monkeypatch.setattr("src.providers.capabilities.execute_capability_tagged", tagged)
    c = TestClient(main.app)
    for path in (f"{prefix}/games", f"{prefix}/games/live", f"{prefix}/games/401",
                 f"{prefix}/games/401/plays", f"{prefix}/games/401/boxscore"):
        r = c.get(path)
        assert r.status_code == 200, (path, r.text)
        assert r.headers["x-live-source"] == "espn"
        assert r.headers["x-live-freshness"] == "fresh"


@pytest.mark.parametrize("sport,prefix,mod,sb,gc", _SPORTS)
def test_provenance_stale_reader_copy_switch_off(monkeypatch, sport, prefix, mod, sb, gc):
    monkeypatch.setattr(settings, "live_fallback_enabled", False)
    b = _board(_game())
    b["is_stale"] = True
    _patch_readers(monkeypatch, mod, board=b)
    r = TestClient(main.app).get(f"{prefix}/games")
    assert r.status_code == 200
    assert r.headers["x-live-freshness"] == "stale"
    assert r.headers["cache-control"] == f"public, max-age={settings.cache_ttl_game}"


def test_switch_off_body_unchanged_route(monkeypatch):
    c = TestClient(main.app)
    b1 = _board(_game(state="weird", home=21))
    b1["games"][0]["isLive"] = True
    b2 = _board(_game(state="weird", home=17))
    b2["games"][0]["isLive"] = True
    d1, d2 = _detail(state="weird", home=21), _detail(state="weird", home=17)
    for switch in (False, True):
        monkeypatch.setattr(settings, "live_fallback_enabled", switch)
    monkeypatch.setattr(settings, "live_fallback_enabled", False)
    _patch_readers(monkeypatch, nfl, board=b1, detail=d1)
    r1 = c.get("/games").json()
    main.scoreboard_cache.clear()
    _patch_readers(monkeypatch, nfl, board=b2, detail=d2)
    r2 = c.get("/games").json()
    assert r2["games"][0]["status"]["state"] == "weird"
    assert r2["games"][0]["homeTeam"]["score"] == 17
    assert r2["games"][0]["isLive"] is True
    g2 = c.get("/games/401").json()
    assert g2["status"]["state"] == "weird" and g2["homeTeam"]["score"] == 17
    assert r1["games"][0]["homeTeam"]["score"] == 21


def _chain_via_reader(monkeypatch, mod):
    async def tagged(sp, cap, reserve_budget=None, **kw):
        fn = {"live_scoreboard": mod.get_scoreboard, "game_summary": mod.get_game_summary}[cap]
        args = [kw["game_key"]] if "game_key" in kw else []
        return "espn", await fn(*args)
    monkeypatch.setattr("src.providers.capabilities.execute_capability_tagged", tagged)


def test_switch_on_normalises_and_guards(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    c = TestClient(main.app)
    _chain_via_reader(monkeypatch, nfl)
    _patch_readers(monkeypatch, nfl, board=_board(_game(state="in", home=21)))
    c.get("/games")
    main.scoreboard_cache.clear()
    b = _board(_game(state="weird", home=17))
    b["games"][0]["isLive"] = True
    _patch_readers(monkeypatch, nfl, board=b)
    g = c.get("/games").json()["games"][0]
    assert g["status"]["state"] != "weird"
    assert g["isLive"] is False
    assert g["homeTeam"]["score"] == 21


@pytest.mark.parametrize("sport,prefix,mod,sb,gc", _SPORTS)
def test_body_shape_same_switch_on_and_off(monkeypatch, sport, prefix, mod, sb, gc):
    _patch_readers(monkeypatch, mod)
    c = TestClient(main.app)
    shapes = []
    for switch in (False, True):
        monkeypatch.setattr(settings, "live_fallback_enabled", switch)
        if switch:
            _chain_via_reader(monkeypatch, mod)
        getattr(main, sb).clear()
        getattr(main, gc).clear()
        live_status.score_guard.reset()
        board = c.get(f"{prefix}/games").json()
        det = c.get(f"{prefix}/games/401").json()
        shapes.append((sorted(board), sorted(board["games"][0]), sorted(det)))
    assert shapes[0] == shapes[1]


def test_cache_hit_keeps_headers_and_live_does_not_mutate_cache(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", False)
    calls = []
    _patch_readers(monkeypatch, nfl, board=_board(_game("1", "in"), _game("2", "pre")), calls=calls)
    c = TestClient(main.app)
    r1 = c.get("/games")
    r2 = c.get("/games")
    assert calls.count("sb") == 1
    assert r2.headers["x-live-source"] == "espn" and r2.headers["x-live-freshness"] == "fresh"
    live = c.get("/games/live")
    assert [g["id"] for g in live.json()["games"]] == ["1"]
    assert live.headers["x-live-source"] == "espn"
    assert len(c.get("/games").json()["games"]) == 2
    assert r1.json() == r2.json()


def test_switch_on_stale_result_not_cached(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    calls = []

    async def tagged(sp, cap, reserve_budget=None, **kw):
        calls.append(cap)
        return "espn", _board(_game())
    monkeypatch.setattr("src.providers.capabilities.execute_capability_tagged", tagged)
    c = TestClient(main.app)
    c.get("/games")
    c.get("/games")
    assert len(calls) == 1  # fresh is cached

    from src.providers.base import CapabilityUnavailable

    async def down(sp, cap, reserve_budget=None, **kw):
        calls.append("down")
        raise CapabilityUnavailable("down")
    monkeypatch.setattr("src.providers.capabilities.execute_capability_tagged", down)
    main.scoreboard_cache.clear()
    r = c.get("/games")
    assert r.status_code == 200 and r.headers["x-live-freshness"] == "stale"
    assert r.headers["cache-control"] == "no-store"
    c.get("/games")
    assert calls.count("down") == 2  # stale never stored in the route cache


def test_bad_game_id_still_400(monkeypatch):
    r = TestClient(main.app).get("/games/bad id!")
    assert r.status_code in (400, 404)


# ---------------------------------------------------------------- SSE provenance event (Phase 29-07)
import asyncio
import json


class _ProvSource:
    def __init__(self, seq):
        self.seq = list(seq)
        self.last_provenance = None

    async def get_scoreboard(self):
        prov = self.seq.pop(0) if len(self.seq) > 1 else self.seq[0]
        self.last_provenance = prov
        return _board(_game())


async def _prov_take(src, n):
    agen = main._sse_scoreboard_stream(src)
    out = []
    async for ev in agen:
        out.append(ev)
        if len(out) >= n:
            break
    await agen.aclose()
    return out


def test_sse_provenance_event_on_change_only(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", True)
    monkeypatch.setattr(main, "SSE_POLL_INTERVAL_SECONDS", 0)
    src = _ProvSource([("espn", "fresh"), ("espn", "fresh"), ("espn", "stale")])
    events = asyncio.run(_prov_take(src, 3))
    names = [e["event"] for e in events]
    assert names == ["provenance", "scoreboard", "provenance"]
    assert json.loads(events[0]["data"]) == {"source": "espn", "freshness": "fresh"}
    assert json.loads(events[2]["data"]) == {"source": "espn", "freshness": "stale"}


def test_sse_switch_off_no_provenance_event(monkeypatch):
    monkeypatch.setattr(settings, "live_fallback_enabled", False)
    monkeypatch.setattr(main, "SSE_POLL_INTERVAL_SECONDS", 0)
    src = _ProvSource([("espn", "fresh"), ("espn", "stale")])
    events = asyncio.run(_prov_take(src, 1))
    assert [e["event"] for e in events] == ["scoreboard"]
