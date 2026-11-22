"""MLB ingest plumbing: ingest_game, backfill enumerator, live discovery. Fake client, no network."""
from tests._pgdb import pg_engine

import asyncio
import copy
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

import src.ingest.backfill as bf
import src.ingest.live as live
from src.ingest.espn_client import EspnIngestClient
from src.ingest.ingest import ingest_game
from src.ingest.live import ingest_final_games
from src.ingest.sports import get_parser
from src.models import Game, Player, PlayerGameStat, TeamGameStat

FIX = Path(__file__).parent / "fixtures" / "mlb"


def load(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))


def run(c):
    return asyncio.run(c)


def _league_ids():
    out = set()

    def walk(o):
        if isinstance(o, dict):
            t = o.get("team")
            if isinstance(t, dict) and t.get("id") is not None:
                out.add(str(t["id"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(load("teams_list"))
    return out


LEAGUE = _league_ids()
SB_ITEMS = EspnIngestClient._scoreboard_items


class FakeClient:
    def __init__(self, summaries=None, types=None, scoreboards=None):
        self.summaries = summaries or {}
        self.types = types or {}
        self.scoreboards = scoreboards or {}
        self.type_calls = []
        self.sb_calls = []
        self.summary_calls = []

    async def get_summary(self, sport, eid):
        self.summary_calls.append(eid)
        return self.summaries[eid]

    async def league_team_ids(self, sport):
        return LEAGUE

    async def list_season_event_ids(self, sport, season, t):
        self.type_calls.append((sport, season, t))
        return list(self.types.get(t, []))

    async def list_scoreboard_event_ids(self, sport, day):
        self.sb_calls.append((sport, day))
        return SB_ITEMS(self.scoreboards.get(day, {}), None, None)


@pytest.fixture
def factory():
    eng = pg_engine()

    return sessionmaker(bind=eng)


@pytest.fixture
def db(factory):
    s = factory()
    yield s
    s.close()


def sid_of(s):
    return str(s["header"]["id"])


def counts(db):
    db.expire_all()
    return db.query(Player).count(), db.query(PlayerGameStat).count(), db.query(TeamGameStat).count()


def ingest(db, summary, **kw):
    sid = sid_of(summary)
    return run(ingest_game(db, FakeClient({sid: summary}), "mlb", sid, **kw))


def test_regular_final_end_to_end_idempotent(db):
    s = load("summary_final_regular")
    r = ingest(db, s)
    assert r.status == "ingested"
    g = db.query(Game).one()
    assert g.box_ingested_at is not None and g.state == "post"
    ts = db.query(TeamGameStat).all()
    assert len(ts) == 2
    home = next(t for t in ts if t.home_away == "home")
    away = next(t for t in ts if t.home_away == "away")
    assert (home.points_for, home.points_against) == (2, 1)
    assert (away.points_for, away.points_against) == (1, 2)
    rows = db.query(PlayerGameStat).all()
    assert len(rows) == r.player_stats > 0
    assert any(p.bat_ab is not None for p in rows) and any(p.pit_outs is not None for p in rows)
    before = counts(db)
    assert ingest(db, s).status == "skipped"
    assert ingest(db, s, force=True).status == "ingested"
    assert counts(db) == before


def test_two_way_player_single_row(db):
    ingest(db, load("summary_final_twoway"))
    p = db.query(Player).filter(Player.espn_id == "39832").one()
    rows = db.query(PlayerGameStat).filter(PlayerGameStat.player_id == p.id).all()
    assert len(rows) == 1
    assert rows[0].bat_ab is not None and rows[0].pit_outs is not None


def test_season_types_and_tie(db):
    spring, post, tied = load("summary_final_spring"), load("summary_final_postseason"), load("summary_tied")
    for s in (spring, post, tied):
        assert ingest(db, s).status == "ingested"
    types = {g.espn_id: g.season_type for g in db.query(Game).all()}
    assert types[sid_of(spring)] == 1
    assert types[sid_of(post)] == 3
    t = db.query(Game).filter(Game.espn_id == sid_of(tied)).one()
    assert t.home_score == t.away_score and t.home_score is not None


def test_postponed_and_not_final_write_no_stats(db):
    assert ingest(db, load("summary_postponed")).status == "terminal"
    assert db.query(Game).one().state == "postponed"
    for name in ("summary_suspended", "summary_in_progress", "summary_pre"):
        assert ingest(db, load(name)).status == "not_final"
    assert counts(db) == (0, 0, 0)


def force_post(summary):
    s = copy.deepcopy(summary)
    t = s["header"]["competitions"][0]["status"]["type"]
    t["state"] = "post"
    t["completed"] = True
    return s


def test_suspended_post_completed_is_not_final_then_resumes(db, factory):
    s = force_post(load("summary_suspended"))
    sid = sid_of(s)
    assert s["header"]["competitions"][0]["status"]["type"]["name"] == "STATUS_SUSPENDED"
    assert ingest(db, s).status == "not_final"
    assert counts(db) == (0, 0, 0)
    g = db.query(Game).one()
    assert g.box_ingested_at is None and g.was_suspended == 1

    # live job also skips it
    g.game_date = datetime(2025, 5, 19)
    db.commit()
    out = run(ingest_final_games(factory, FakeClient({sid: s}), datetime(2025, 5, 20)))
    assert out["ingested"] == 0
    assert counts(db) == (0, 0, 0)

    # resumed and finished: normal ingest, flag stays set
    done = load("summary_final_regular")
    done["header"]["id"] = sid
    db.expire_all()
    assert ingest(db, done).status == "ingested"
    db.expire_all()
    g = db.query(Game).one()
    assert g.was_suspended == 1 and g.box_ingested_at is not None


def test_non_club_event_excluded(db):
    s = load("summary_final_regular")
    s["header"]["competitions"][0]["competitors"][1]["team"]["id"] = "31"
    assert ingest(db, s).status == "excluded"
    assert db.query(Game).one().state == "excluded"
    assert counts(db) == (0, 0, 0)


def test_enumerate_mlb_order_and_dedupe():
    c = FakeClient(types={2: ["a", "b"], 3: ["c", "a"], 1: ["d"]})
    refs = run(bf._enumerate_mlb(c, 2025))
    assert [t for _, _, t in c.type_calls] == [2, 3, 1]
    assert [(r.id, r.season_type) for r in refs] == [("a", 2), ("b", 2), ("c", 3), ("d", 1)]
    assert "mlb" in bf.ENUMERATORS


def test_run_backfill_mlb_limit(tmp_path):
    s = load("summary_final_regular")
    eng = pg_engine()

    c = FakeClient({"x1": s, "x2": s, "x3": s}, types={2: ["x1", "x2", "x3"]})
    run(bf.run_backfill("mlb", [2025], limit=2, engine=eng, client=c,
                        failures_path=tmp_path / "f.json", progress=lambda m: None))
    assert len(c.summary_calls) == 2
    with sessionmaker(bind=eng)() as q:
        assert q.query(Game).count() >= 1
    eng.dispose()


def test_season_list_uses_calendar_years():
    p = get_parser("mlb")
    assert p.season_range(5, p.current_espn_year(date(2026, 10, 21))) == [2026, 2025, 2024, 2023, 2022]
    assert p.season_range(5, p.current_espn_year(date(2027, 2, 10))) == [2026, 2025, 2024, 2023, 2022]


def test_discover_by_day_and_doubleheader(factory):
    now = datetime(2025, 5, 19, 12, 0)
    c = FakeClient(scoreboards={"20250519": load("scoreboard_day"), "20250520": load("scoreboard_doubleheader")})
    n = run(live.discover_games(factory, c, ("mlb",), now))
    s = factory()
    ids = {g.espn_id for g in s.query(Game).filter(Game.sport == "mlb").all()}
    s.close()
    assert {"401766602", "401695041"} <= ids
    assert len(ids) >= 8 and n >= len(ids)


def test_offseason_makes_no_mlb_requests(factory):
    c = FakeClient()
    assert run(live.discover_games(factory, c, ("mlb",), datetime(2026, 12, 15))) == 0
    assert c.sb_calls == []
    run(live._discover_fallback(factory, c, "mlb", datetime(2027, 1, 15)))
    assert c.type_calls == []


def test_live_sports_includes_mlb():
    assert "mlb" in live.LIVE_SPORTS


def test_list_season_event_ids_paging():
    async def go():
        c = EspnIngestClient()
        urls = []

        async def fake(url, params=None, allow_404=False):
            urls.append(url)
            p = params["page"]
            refs = {1: ["1", "2"], 2: ["2", "3"]}[p]
            return {"pageIndex": p, "pageCount": 2,
                    "items": [{"$ref": f"http://x/events/{i}?lang=en"} for i in refs]}

        c._get_json = fake
        mlb = await c.list_season_event_ids("mlb", 2025, 2)
        nba = await c.list_nba_event_ids(2025, 2)
        return mlb, nba, urls

    mlb, nba, urls = run(go())
    assert mlb == ["1", "2", "3"] and nba == mlb
    assert "baseball/leagues/mlb" in urls[0] and "basketball/leagues/nba" in urls[-1]
