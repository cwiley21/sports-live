"""Live discovery / final-game ingest job tests: fake client, migrated PostgreSQL, no network."""
import asyncio
import copy
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

import src.ingest.live as live
from src.ingest.live import discover_games, ingest_final_games, register_ingest_jobs
from src.models import Game, PlayerGameStat
from tests._pgdb import pg_engine

FIX = Path(__file__).parent / "fixtures" / "ingest"
NBA = json.loads((FIX / "nba_summary_final.json").read_text(encoding="utf-8"))
SB = json.loads((FIX / "scoreboard_day.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 3, 11, 12, 0)  # fixture game is 2026-03-10 23:00 UTC


def run(c):
    return asyncio.run(c)


def mutate(summary, *, state=None, name=None, completed=None, season_type=None):
    s = copy.deepcopy(summary)
    comp = s["header"]["competitions"][0]
    if state is not None:
        comp["status"]["type"]["state"] = state
    if name is not None:
        comp["status"]["type"]["name"] = name
    if completed is not None:
        comp["status"]["type"]["completed"] = completed
    if season_type is not None:
        s["header"]["season"]["type"] = season_type
    return s


class FakeClient:
    def __init__(self, summary=NBA, summaries=None, league=("20", "29")):
        self.summary = summary
        self.summaries = summaries or {}
        self.league = set(league)
        self.fetched = []

    async def get_summary(self, sport, eid):
        self.fetched.append(eid)
        v = self.summaries.get(eid, self.summary)
        if isinstance(v, Exception):
            raise v
        return v

    async def league_team_ids(self, sport):
        return self.league

    async def list_scoreboard_event_ids(self, sport, day):
        if sport == "nba" and day == "20260311":
            return [{"id": e["id"], "state": e["status"]["type"]["state"], "date": e["date"]} for e in SB["events"]]
        return []


@pytest.fixture
def factory():
    eng = pg_engine()
    return sessionmaker(bind=eng)


def add(factory, eid, start, state="post", **kw):
    s = factory()
    s.add(Game(espn_id=eid, sport="nba", state=state, game_date=start, **kw))
    s.commit()
    s.close()


def game(factory, eid):
    s = factory()
    try:
        g = s.query(Game).filter(Game.espn_id == eid).one()
        s.expunge(g)
        return g
    finally:
        s.close()


def test_final_game_ingested_once_without_predictions(factory):
    add(factory, "A", NOW - timedelta(hours=14))
    c = FakeClient()
    r = run(ingest_final_games(factory, c, NOW))
    assert r["ingested"] == 1
    assert game(factory, "A").box_ingested_at is not None
    s = factory()
    assert s.query(PlayerGameStat).count() > 0
    s.close()
    run(ingest_final_games(factory, c, NOW))
    assert c.fetched == ["A"]


def test_inside_buffer_not_fetched(factory):
    add(factory, "B", NOW - timedelta(hours=1))
    c = FakeClient()
    run(ingest_final_games(factory, c, NOW))
    assert c.fetched == []


def test_buffer_game_not_final_by_start_time_not_ingested(factory):
    # past 4h prefilter but fresh summary still in progress -> no stats
    add(factory, "C", NOW - timedelta(hours=5), state="in")
    c = FakeClient(mutate(NBA, state="in", completed=False, name="STATUS_IN_PROGRESS"))
    run(ingest_final_games(factory, c, NOW))
    assert game(factory, "C").box_ingested_at is None and game(factory, "C").state == "in"


def test_cap_25_most_recent(factory):
    for i in range(30):
        add(factory, f"G{i:02d}", NOW - timedelta(hours=5 + i), state="in")
    c = FakeClient(mutate(NBA, state="in", completed=False, name="STATUS_IN_PROGRESS"))
    run(ingest_final_games(factory, c, NOW))
    assert len(c.fetched) == 25
    assert set(c.fetched) == {f"G{i:02d}" for i in range(25)}


@pytest.mark.parametrize("name,state", [("STATUS_POSTPONED", "postponed"), ("STATUS_CANCELED", "canceled")])
def test_postponed_canceled_terminal_never_refetched(factory, name, state):
    add(factory, "P", NOW - timedelta(hours=6), state="pre")
    c = FakeClient(mutate(NBA, state="pre", name=name, completed=False))
    run(ingest_final_games(factory, c, NOW))
    assert game(factory, "P").state == state
    run(ingest_final_games(factory, c, NOW))
    assert c.fetched == ["P"]


def test_stale_marked_without_fetch_and_no_cap_use(factory):
    add(factory, "OLD", NOW - timedelta(days=9), state="pre")
    for i in range(25):
        add(factory, f"N{i:02d}", NOW - timedelta(hours=5 + i), state="in")
    c = FakeClient(mutate(NBA, state="in", completed=False, name="STATUS_IN_PROGRESS"))
    run(ingest_final_games(factory, c, NOW))
    assert game(factory, "OLD").state == "stale"
    assert "OLD" not in c.fetched and len(c.fetched) == 25


def test_excluded_fetched_once(factory):
    add(factory, "X", NOW - timedelta(hours=14))
    c = FakeClient(mutate(NBA, season_type=5))
    run(ingest_final_games(factory, c, NOW))
    run(ingest_final_games(factory, c, NOW))
    assert game(factory, "X").state == "excluded"
    assert c.fetched == ["X"]


def test_preseason_ingested(factory):
    add(factory, "S", NOW - timedelta(hours=14))
    run(ingest_final_games(factory, FakeClient(mutate(NBA, season_type=1)), NOW))
    g = game(factory, "S")
    assert g.season_type == 1 and g.box_ingested_at is not None


def test_one_failure_does_not_stop_rest(factory):
    add(factory, "F1", NOW - timedelta(hours=14))
    add(factory, "F2", NOW - timedelta(hours=15))
    c = FakeClient(summaries={"F1": RuntimeError("boom")})
    r = run(ingest_final_games(factory, c, NOW))
    assert r["failed"] == 1 and r["ingested"] == 1
    assert game(factory, "F2").box_ingested_at is not None


def test_discovery_idempotent_and_keeps_terminal(factory):
    c = FakeClient()
    n1 = run(discover_games(factory, c, ("nba",), NOW))
    n2 = run(discover_games(factory, c, ("nba",), NOW))
    assert n1 == n2 == len(SB["events"])
    s = factory()
    assert s.query(Game).count() == len(SB["events"])
    first = SB["events"][0]["id"]
    for st in ("postponed", "canceled", "stale", "excluded"):
        g = s.query(Game).filter(Game.espn_id == first).one()
        g.state = st
        s.commit()
        run(discover_games(factory, c, ("nba",), NOW))
        s.refresh(g)
        assert g.state == st
    s.close()


def test_fallback_stubs_have_dates_and_skip_undated(factory, monkeypatch):
    monkeypatch.setattr(live, "SCOREBOARD_DAY_SUPPORTED", False)

    class FB(FakeClient):
        async def list_season_event_ids(self, sport, season, t):
            return ["d1", "nodate"] if t == 2 else []

        async def get_core_event(self, sport, eid):
            return {"date": "2026-03-12T00:00Z"} if eid == "d1" else {}

    n = run(discover_games(factory, FB(), ("nba",), NOW))
    assert n == 1
    assert game(factory, "d1").game_date == datetime(2026, 3, 12, 0, 0)
    s = factory()
    assert s.query(Game).filter(Game.espn_id == "nodate").count() == 0


def test_register_jobs_and_main_import():
    class Sched:
        def __init__(self):
            self.ids = []

        def add_job(self, fn, trigger, id=None, **kw):
            self.ids.append(id)

    s = Sched()
    register_ingest_jobs(s, last_success_fn=lambda _id: None)
    assert s.ids == ["ingest_final_games", "discover_games", "refresh_rosters_all",
                     "refresh_player_bios", "refresh_rosters_upcoming"]
    import main  # noqa: F401


def test_first_run_at_catches_up_after_restart():
    from datetime import timedelta
    from src.ingest.live import STARTUP_DELAY, first_run_at
    now = datetime(2026, 11, 11, 12, 0)
    six = timedelta(hours=6)
    # Never ran, or overdue: fire shortly after startup instead of a full interval later.
    assert first_run_at("j", six, now, lambda _id: None) == now + STARTUP_DELAY
    assert first_run_at("j", six, now, lambda _id: now - timedelta(days=8)) == now + STARTUP_DELAY
    # Ran recently: keep the cadence so frequent restarts do not re-run it.
    recent = now - timedelta(hours=1)
    assert first_run_at("j", six, now, lambda _id: recent) == recent + six

    def boom(_id):
        raise RuntimeError("db down")
    assert first_run_at("j", six, now, boom) == now + STARTUP_DELAY


def test_register_sets_utc_first_runs_for_sweeps_only():
    from datetime import timezone

    class Sched:
        def __init__(self):
            self.kw = {}

        def add_job(self, fn, trigger, id=None, **kw):
            self.kw[id] = kw

    s = Sched()
    now = datetime(2026, 11, 11, 12, 0)
    register_ingest_jobs(s, now=now, last_success_fn=lambda _id: None)
    for job in ("discover_games", "refresh_rosters_all", "refresh_player_bios"):
        assert s.kw[job]["next_run_time"].tzinfo is timezone.utc
    assert s.kw["refresh_rosters_all"]["hours"] == 3
    assert s.kw["refresh_player_bios"]["hours"] == 24
    for job in ("ingest_final_games", "refresh_rosters_upcoming"):
        assert "next_run_time" not in s.kw[job]
