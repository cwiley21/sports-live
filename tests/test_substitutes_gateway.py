"""Plan 30-06: DB-first NFL summary and box score through LiveGateway, routes, SSE, settlement."""
import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

import main
from src.data import live_gateway
from src.models import NflverseGame, NflversePlay

FINAL, PRE, UNPUB, LIVE = "990101", "990102", "990103", "990104"
FUTURE = datetime(2099, 1, 1, tzinfo=timezone.utc)
PAST = datetime(2024, 9, 15, 17, 0, tzinfo=timezone.utc)


def _g(gid, espn, week, scores, kick):
    return NflverseGame(game_id=gid, season=2024, season_type="REG", week=week,
                        gameday=datetime(2024, 9, week), home_team="KC", away_team="BAL", espn=espn,
                        kickoff_utc=kick, home_score=None if scores is None else scores[0],
                        away_score=None if scores is None else scores[1])


@pytest.fixture
def seeded(pg_session, pg_db_engine, monkeypatch):
    pg_session.add_all([
        _g("2024_01_BAL_KC", FINAL, 1, (27, 20), PAST),
        _g("2024_02_BAL_KC", PRE, 2, None, FUTURE),
        _g("2024_03_BAL_KC", UNPUB, 3, (24, 10), PAST),
        _g("2024_04_BAL_KC", LIVE, 4, None, PAST),
    ])
    pg_session.add(NflversePlay(game_id="2024_01_BAL_KC", play_id=1, season=2024, season_type="REG",
                                week=1, posteam="KC", defteam="BAL", rush_attempt=1, yards_gained=5,
                                rusher_player_id="RB9", rusher_player_name="R.Back"))
    pg_session.commit()
    monkeypatch.setattr("src.core.database.SessionLocal", sessionmaker(bind=pg_db_engine))
    main.game_cache.clear() if hasattr(main.game_cache, "clear") else None
    return pg_session


@pytest.fixture
def espn_calls(monkeypatch):
    calls = []

    async def rec(*a, **k):
        calls.append((a, k))
        raise AssertionError("ESPN must not be called")

    gw = live_gateway.LiveGateway
    monkeypatch.setattr(gw, "_run", rec)
    monkeypatch.setattr(gw, "_boxscore_espn", rec)
    return calls


@pytest.fixture
def client():
    from tests._admin_helpers import client_for
    return client_for(main.app)


@pytest.mark.parametrize("flag", [True, False])
def test_final_summary_route_db(seeded, espn_calls, client, monkeypatch, flag):
    monkeypatch.setattr(main.settings, "live_fallback_enabled", flag, raising=False)
    main.game_cache.clear()
    r = client.get(f"/games/{FINAL}")
    assert r.status_code == 200
    assert r.headers["X-Live-Source"] == "db" and r.headers["X-Live-Freshness"] == "fresh"
    assert "max-age" in r.headers["Cache-Control"] and "no-store" not in r.headers["Cache-Control"]
    main.GameDetail.model_validate(r.json())
    assert espn_calls == []


@pytest.mark.parametrize("gid", [PRE, LIVE])
def test_incomplete_summary_no_store(seeded, espn_calls, client, gid):
    main.game_cache.clear()
    r = client.get(f"/games/{gid}")
    assert r.status_code == 200 and r.headers["X-Live-Source"] == "db"
    assert r.headers["Cache-Control"] == "no-store"
    assert espn_calls == []


@pytest.mark.parametrize("flag", [True, False])
def test_published_box_route(seeded, espn_calls, client, monkeypatch, flag):
    monkeypatch.setattr(main.settings, "live_fallback_enabled", flag, raising=False)
    r = client.get(f"/games/{FINAL}/boxscore")
    assert r.status_code == 200 and r.headers["X-Live-Source"] == "nflverse"
    assert r.json()["homeTeam"]["categories"]
    assert "max-age" in r.headers["Cache-Control"]
    assert espn_calls == []


def test_unpublished_final_box_no_espn_route(seeded, espn_calls, client):
    r = client.get(f"/games/{UNPUB}/boxscore")
    assert r.status_code == 200 and r.headers["X-Live-Source"] == "nflverse"
    assert r.json()["homeTeam"]["categories"] == []
    assert r.headers["Cache-Control"] == "no-store"
    assert espn_calls == []


@pytest.mark.parametrize("exc", [
    httpx.HTTPStatusError("403", request=httpx.Request("GET", "http://x"), response=httpx.Response(403)),
    main.CapabilityUnavailable("down"),
])
def test_pending_box_espn_down_empty(seeded, client, monkeypatch, exc):
    async def boom(self, gid):
        raise exc

    monkeypatch.setattr(live_gateway.LiveGateway, "_boxscore_espn", boom)
    r = client.get(f"/games/{LIVE}/boxscore")
    assert r.status_code == 200 and r.json()["homeTeam"]["categories"] == []
    assert r.headers["X-Live-Source"] == "nflverse" and r.headers["Cache-Control"] == "no-store"


def test_unknown_id_espn_failure_503(seeded, client, monkeypatch):
    async def boom(self, *a, **k):
        raise main.CapabilityUnavailable("down")

    monkeypatch.setattr(live_gateway.LiveGateway, "_run", boom)
    main.game_cache.clear()
    assert client.get("/games/555555").status_code == 503


def _collect(source, gid, stop_after):
    async def go():
        events = []
        real_sleep = asyncio.sleep

        sleeps = []

        async def nosleep(*a, **k):
            sleeps.append(1)
            if len(sleeps) >= 3:
                raise asyncio.CancelledError()
            await real_sleep(0)

        orig = main.asyncio.sleep
        main.asyncio.sleep = nosleep
        try:
            async for ev in main._sse_game_stream(source, gid):
                events.append(ev["event"])
                if len(events) >= stop_after:
                    break
        except asyncio.CancelledError:
            pass
        finally:
            main.asyncio.sleep = orig
        return events

    return asyncio.run(go())


def test_sse_game_stream_final_ends(seeded, espn_calls):
    assert _collect(main._GatewaySSESource("nfl"), FINAL, 5) == ["update", "end"]


def test_sse_game_stream_nonfinal_stays_open(seeded, espn_calls):
    events = _collect(main._GatewaySSESource("nfl"), PRE, 3)
    assert events == ["update"]
    assert "end" not in events


def test_settlement_require_fresh_ignores_db(seeded, monkeypatch):
    import src.data.nfl as nfl

    async def boom(*a, **k):
        raise RuntimeError("espn down")

    monkeypatch.setattr(nfl.espn_transport, "get_json", boom)
    with pytest.raises(Exception):
        asyncio.run(nfl.get_game_summary(FINAL, require_fresh=True))


def test_no_substitute_imports_in_settlement():
    import pathlib
    for p in list(pathlib.Path("src/settlement").rglob("*.py")) + [pathlib.Path("src/data/nfl.py")]:
        text = p.read_text(encoding="utf-8")
        assert "db_substitutes" not in text and "db_boxscore" not in text, p


def test_other_sports_untouched(seeded, monkeypatch):
    calls = []

    async def rec(self, capability, *a, **k):
        calls.append((self.sport, capability))
        return live_gateway.LiveResult({"gameId": "x"}, "espn", "fresh")

    monkeypatch.setattr(live_gateway.LiveGateway, "_run", rec)
    for sport in ("nba", "mlb"):
        asyncio.run(live_gateway.for_sport(sport).summary(FINAL))
        asyncio.run(live_gateway.for_sport(sport).boxscore(FINAL))
    assert len(calls) == 4
