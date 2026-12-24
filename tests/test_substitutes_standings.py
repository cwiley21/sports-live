"""Database-built NFL/NBA standings: static group map and build_db_standings."""
import json
from pathlib import Path

from src.data.standings_conferences import NBA_GROUPS, NFL_GROUPS
from src.nba_analytics.teams import current_team_ids
from src.nflverse.teams import TEAM_INFO as NFL_TEAM_INFO, normalise_abbr

FIXTURES = Path(__file__).parent / "fixtures" / "standings"


def _fixture_map(sport, key):
    data = json.loads((FIXTURES / f"{sport}_standings.json").read_text(encoding="utf-8"))
    out = {}
    for conf in data["children"]:
        for div in conf["children"]:
            for e in div["standings"]["entries"]:
                out[e["team"][key]] = (conf["name"], conf["abbreviation"], div["name"], div["abbreviation"])
    return out


def test_groups_match_fixtures():
    assert NFL_GROUPS == _fixture_map("nfl", "abbreviation")
    assert NBA_GROUPS == _fixture_map("nba", "id")


def test_groups_cover_all_teams():
    assert set(NFL_GROUPS) == {normalise_abbr(t["abbr"]) for t in NFL_TEAM_INFO.values()}
    assert len(NFL_GROUPS) == 32
    assert set(NBA_GROUPS) == set(current_team_ids())
    assert len(NBA_GROUPS) == 30


# ------------------------------------------------------------------ builder
from datetime import datetime, timezone  # noqa: E402

import pytest  # noqa: E402

from src.data.standings_db import build_db_standings  # noqa: E402
from src.data.standings_models import StandingsResponse  # noqa: E402
from src.models import Game, NflverseGame  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def lab_db(pg_session):
    try:
        yield pg_session
    finally:
        pg_session.rollback()


def _n(db, gid, week, home, away, hs, as_, st="REG", season=2026):
    db.add(NflverseGame(game_id=gid, season=season, season_type=st, week=week,
                        gameday=datetime(season, 9, min(week, 28)), home_team=home,
                        away_team=away, home_score=hs, away_score=as_))


_ids = iter(range(1, 10_000))


def _b(db, home, away, hs, as_, day, st=2, season=2026, completed=True):
    i = next(_ids)
    db.add(Game(espn_id=f"t30-03-{i}-{day}", sport="nba", season=season, season_type=st,
                game_date=datetime(2026, 11, day), home_team_id=home, away_team_id=away,
                home_score=hs, away_score=as_, state="post" if completed else "in",
                completed=completed))


def _teams(resp):
    return {t.abbreviation: t for c in resp.conferences for d in c.divisions for t in d.teams}


def _seed_nfl(db):
    _n(db, "g1", 1, "KC", "DEN", 30, 10)   # KC +20
    _n(db, "g2", 2, "KC", "LV", 20, 17)    # KC +3
    _n(db, "g3", 1, "BUF", "MIA", 20, 17)  # BUF 1-0 +3
    _n(db, "g4", 2, "BUF", "NE", 40, 10)   # BUF 2-0 +33
    _n(db, "g5", 3, "KC", "BUF", 10, 10)   # tie
    _n(db, "g6", 4, "KC", "SEA", None, None)  # unplayed: season still in progress
    db.flush()


def test_nfl_sort(lab_db):
    _seed_nfl(lab_db)
    r = build_db_standings(lab_db, "nfl", now=NOW)
    afc = [c for c in r.conferences if c.abbreviation == "AFC"][0]
    top = [t.abbreviation for t in afc.seeded[:2]]
    # BUF 2-0-1 and KC 2-0-1 tie on win pct and wins; BUF diff +33 beats KC +23
    assert top == ["BUF", "KC"]
    assert [c.abbreviation for c in r.conferences] == ["AFC", "NFC"]
    assert len(afc.seeded) == 16
    east = [d for d in afc.divisions if d.abbreviation == "EAST"][0]
    assert east.teams[0].abbreviation == "BUF"
    assert r.season == 2026 and r.diff_label == "point" and r.phase == "in_season"


def test_nfl_relocated_codes_counted(lab_db):
    """WR-04: nflverse uses SD (2016) and OAK (2016-2019); those games count for LAC and LV."""
    _n(lab_db, "r1", 1, "OAK", "SD", 24, 17, season=2016)
    _n(lab_db, "r2", 2, "KC", "OAK", 30, 20, season=2016)
    lab_db.flush()
    teams = _teams(build_db_standings(lab_db, "nfl", season=2016, now=NOW))
    assert (teams["LV"].wins, teams["LV"].losses) == (1, 1)
    assert (teams["LAC"].wins, teams["LAC"].losses) == (0, 1)
    assert (teams["KC"].wins, teams["KC"].losses) == (1, 0)


def test_nfl_tie_counted_half(lab_db):
    _seed_nfl(lab_db)
    t = _teams(build_db_standings(lab_db, "nfl", now=NOW))["KC"]
    assert (t.wins, t.losses, t.ties) == (2, 0, 1)
    assert t.win_pct == pytest.approx(2.5 / 3)
    assert _teams(build_db_standings(lab_db, "nfl", now=NOW))["SEA"].win_pct == 0.0


def test_nba_games_behind(lab_db):
    # 17 BKN, 28 TOR, 2 BOS (East). BOS 2-0, TOR 1-1, BKN 0-2 vs each other
    _b(lab_db, "2", "28", 100, 90, 1)
    _b(lab_db, "2", "17", 100, 90, 2)
    _b(lab_db, "28", "17", 100, 90, 3)
    lab_db.flush()
    r = build_db_standings(lab_db, "nba", now=NOW)
    t = _teams(r)
    assert t["BOS"].games_behind == 0.0
    assert t["TOR"].games_behind == 1.0
    assert t["BKN"].games_behind == 2.0
    east = r.conferences[0]
    assert [x.abbreviation for x in east.seeded[:2]] == ["BOS", "TOR"]
    assert east.cut_line_after == 6 and east.play_in == (7, 10)


def test_seed_zone_clincher_none(lab_db):
    _seed_nfl(lab_db)
    _b(lab_db, "2", "28", 100, 90, 1)
    lab_db.flush()
    for sport in ("nfl", "nba"):
        r = build_db_standings(lab_db, sport, now=NOW)
        for c in r.conferences:
            for t in c.seeded:
                assert t.seed is None and t.zone is None and t.clincher is None


def test_nba_freshness_stamp(lab_db):
    _b(lab_db, "2", "28", 100, 90, 1)
    _b(lab_db, "2", "17", 100, 90, 5)
    _b(lab_db, "28", "17", 100, 90, 9, completed=False)   # not final: ignored
    lab_db.flush()
    r = build_db_standings(lab_db, "nba", now=NOW)
    assert r.updated_at == "2026-11-05T00:00:00+00:00"
    assert not r.is_stale


def test_phase_rules(lab_db):
    _n(lab_db, "p1", 1, "KC", "DEN", 10, 3)
    _n(lab_db, "p2", 2, "KC", "LV", None, None)
    lab_db.flush()
    assert build_db_standings(lab_db, "nfl", now=NOW).phase == "in_season"
    _n(lab_db, "p3", 19, "KC", "BUF", 10, 3, st="POST")
    lab_db.flush()
    assert build_db_standings(lab_db, "nfl", now=NOW).phase == "postseason"
    lab_db.query(NflverseGame).filter(NflverseGame.game_id == "p2").update({"home_score": 1, "away_score": 0})
    lab_db.flush()
    r = build_db_standings(lab_db, "nfl", now=NOW)
    assert r.phase == "offseason" and r.chip == "2026 final"
    _b(lab_db, "2", "28", 100, 90, 1)
    lab_db.flush()
    assert build_db_standings(lab_db, "nba", now=NOW).phase == "in_season"
    _b(lab_db, "2", "28", 100, 90, 2, st=5)
    lab_db.flush()
    r = build_db_standings(lab_db, "nba", now=NOW)
    assert r.phase == "postseason" and r.chip == "2025-26 playoffs"


def test_none_without_finals(lab_db):
    _n(lab_db, "x1", 1, "KC", "DEN", None, None)
    lab_db.flush()
    assert build_db_standings(lab_db, "nfl", now=NOW) is None
    assert build_db_standings(lab_db, "nba", now=NOW) is None
    assert build_db_standings(lab_db, "nfl", season=1999, now=NOW) is None


def test_mlb_rejected(lab_db):
    with pytest.raises(ValueError):
        build_db_standings(lab_db, "mlb")
    with pytest.raises(ValueError):
        build_db_standings(lab_db, "nhl")


def test_response_validates(lab_db):
    _seed_nfl(lab_db)
    _b(lab_db, "2", "28", 100, 90, 1)
    lab_db.flush()
    for sport in ("nfl", "nba"):
        r = build_db_standings(lab_db, sport, now=NOW)
        assert StandingsResponse.model_validate(r.model_dump()) == r
        assert sum(len(d.teams) for c in r.conferences for d in c.divisions) == (32 if sport == "nfl" else 30)


def test_home_away_streak_last_ten(lab_db):
    # TOR (28): L at home, then 3 wins away, then ... newest last
    _b(lab_db, "28", "17", 90, 100, 1)   # TOR home L
    _b(lab_db, "17", "28", 90, 100, 2)   # TOR away W
    _b(lab_db, "2", "28", 90, 100, 3)    # TOR away W
    _b(lab_db, "28", "2", 100, 90, 4)    # TOR home W
    lab_db.flush()
    t = _teams(build_db_standings(lab_db, "nba", now=NOW))["TOR"]
    assert t.home == "1-1" and t.away == "2-0"
    assert t.streak == "W3"
    assert t.last_ten == "3-1"
    assert t.diff == 10 * 3 - 10
    assert _teams(build_db_standings(lab_db, "nba", now=NOW))["BOS"].streak == "L2"


# ------------------------------------------------------------------ route (plan 07)
import httpx  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402

from src.core import database as core_database  # noqa: E402
from src.core.resilience import RetryPolicy, espn_circuit_breaker  # noqa: E402
from src.core import upstream  # noqa: E402
from src.data import standings_service as svc  # noqa: E402
from src.providers.espn import transport as espn_transport  # noqa: E402

UNAVAILABLE = "Standings are unavailable right now."


class _Espn:
    def __init__(self):
        self.requests = []
        self.fail = True

    def __call__(self, request):
        self.requests.append(request)
        if self.fail:
            return httpx.Response(500, json={"error": "boom"})
        path = request.url.path
        sport = "nfl" if "/nfl/" in path else "nba" if "/nba/" in path else "mlb"
        if "standings" in path:
            data = json.loads((FIXTURES / f"{sport}_standings.json").read_text(encoding="utf-8"))
            return httpx.Response(200, json=data)
        return httpx.Response(200, json={"events": []})


@pytest.fixture
def espn(monkeypatch):
    fake = _Espn()

    @asynccontextmanager
    async def factory(*, timeout=5.0, provider="espn"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            yield client

    monkeypatch.setattr(espn_transport, "upstream_client", factory)
    monkeypatch.setattr(svc, "espn_live_policy", lambda: RetryPolicy(max_retries=0, base_delay=0, timeout=1))
    monkeypatch.setattr(svc, "_now", lambda: NOW)
    for cache in (svc._standings_cache, svc._season_cache, svc._bracket_live_cache,
                  svc._bracket_final_cache, svc._default_sport_cache):
        cache._fresh.clear()
        cache._last_known.clear()
    upstream._inflight.clear()
    espn_circuit_breaker.record_success()
    yield fake
    espn_circuit_breaker.record_success()
    upstream._inflight.clear()


@pytest.fixture
def client(espn, lab_db, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    class _Shared:
        def __getattr__(self, name):
            return getattr(lab_db, name)

        def close(self):
            pass

    monkeypatch.setattr(core_database, "SessionLocal", lambda: _Shared())
    return TestClient(app)


def test_nfl_db_first_no_espn_request(client, espn, lab_db):
    _seed_nfl(lab_db)
    r = client.get("/standings/nfl?season=2026")
    assert r.status_code == 200
    assert espn.requests == []
    assert r.headers["X-Live-Source"] == "db"
    assert "public" in r.headers["Cache-Control"]
    for c in r.json()["conferences"]:
        for t in c["seeded"]:
            assert t["seed"] is None and t["clincher"] is None


def test_nba_db_first_and_updated_at(client, espn, lab_db):
    _b(lab_db, "2", "28", 100, 90, 1)
    _b(lab_db, "2", "17", 100, 90, 5)
    lab_db.flush()
    r = client.get("/standings/nba?season=2026")
    assert r.status_code == 200 and espn.requests == []
    assert r.headers["X-Live-Source"] == "db"
    assert r.json()["updated_at"].startswith("2026-11-05")


def test_mlb_still_503_generic_when_espn_fails(client, espn):
    r = client.get("/standings/mlb?season=2026")
    assert r.status_code == 503
    assert r.json()["error"] == UNAVAILABLE
    assert "X-Live-Source" not in r.headers


def test_empty_db_falls_through_to_espn_then_503(client, espn):
    r = client.get("/standings/nfl?season=2026")
    assert r.status_code == 503 and r.json()["error"] == UNAVAILABLE
    assert espn.requests


def test_empty_db_espn_ok_has_no_live_source_header(client, espn):
    espn.fail = False
    r = client.get("/standings/nfl?season=2026")
    assert r.status_code == 200
    assert "X-Live-Source" not in r.headers


def test_works_with_switch_on_and_off(client, espn, lab_db, monkeypatch):
    _seed_nfl(lab_db)
    bodies = []
    for flag in (True, False):
        monkeypatch.setattr(svc.settings, "live_fallback_enabled", flag, raising=False)
        r = client.get("/standings/nfl?season=2026")
        assert r.status_code == 200 and r.headers["X-Live-Source"] == "db"
        bodies.append(r.json())
    assert espn.requests == []
    assert bodies[0]["conferences"] == bodies[1]["conferences"]


def test_bracket_still_espn_only(client, espn, lab_db):
    _seed_nfl(lab_db)
    r = client.get("/standings/nfl/bracket?season=2026")
    assert r.status_code == 503
    assert espn.requests
