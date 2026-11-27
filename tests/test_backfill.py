"""Backfill tests: fake client + tmp DB, no network."""
import asyncio
import json
import os
from datetime import date
from pathlib import Path

import pytest

import src.ingest.backfill as bf
from src.ingest.espn_client import IngestFetchError
from src.ingest.sports import get_parser
from src.models import Game

FIX = Path(__file__).parent / "fixtures" / "ingest"
SUMMARY = json.loads((FIX / "nba_summary_final.json").read_text(encoding="utf-8"))


class FakeClient:
    def __init__(self, ids=("g1", "g2", "g3", "g4", "g5"), bad=("g3",)):
        self.ids = list(ids)
        self.bad = set(bad)
        self.calls = []
        self.nba_types = []
        self.nfl_weeks = {}  # (type, week) -> ids
        self.nfl_calls = []

    async def get_summary(self, sport, eid):
        self.calls.append(eid)
        if eid in self.bad:
            raise IngestFetchError(f"http://x/{eid}", 500, "boom")
        return SUMMARY

    async def league_team_ids(self, sport):
        pg = get_parser(sport).parse_game(SUMMARY)
        return {pg.home_team_id, pg.away_team_id}

    async def list_nba_event_ids(self, season, t):
        self.nba_types.append(t)
        return self.ids if t == 2 else []

    async def list_nfl_week_event_ids(self, season, t, w):
        self.nfl_calls.append((t, w))
        return self.nfl_weeks.get((t, w), [])


@pytest.fixture
def engine(pg_db_engine):
    return pg_db_engine


def run(coro):
    return asyncio.run(coro)


def go(engine, client, tmp_path, seasons=(2025,), **kw):
    lines = []
    res = run(bf.run_backfill("nba", list(seasons), engine=engine, client=client,
                              failures_path=tmp_path / "f.json", progress=lines.append, **kw))
    return res, lines


def test_first_run_second_run_and_summary(engine, tmp_path):
    c = FakeClient()
    res, lines = go(engine, c, tmp_path)
    assert res["ingested"] == 4 and res["failed"] == 1
    fails = json.loads((tmp_path / "f.json").read_text())
    assert [f["id"] for f in fails] == ["g3"] and fails[0]["season"] == 2025
    assert any("g3" in l for l in lines) and any("ETA" in l for l in lines)
    # second run: 4 skipped, only the failed one is refetched
    c2 = FakeClient()
    res2, _ = go(engine, c2, tmp_path)
    assert res2["ingested"] == 0 and res2["skipped"] == 4
    assert c2.calls == ["g3"]


def test_retry_failed_only_touches_failed(engine, tmp_path):
    go(engine, FakeClient(), tmp_path)
    c = FakeClient(bad=())
    res, _ = go(engine, c, tmp_path, retry_failed=True)
    assert c.calls == ["g3"] and res["ingested"] == 1
    assert json.loads((tmp_path / "f.json").read_text()) == []
    assert c.nba_types == []  # no enumeration in retry mode


def test_limit_and_force(engine, tmp_path):
    c = FakeClient(bad=())
    res, _ = go(engine, c, tmp_path, limit=2)
    assert res["fetched"] == 2 and len(c.calls) == 2
    c2 = FakeClient(bad=())
    go(engine, c2, tmp_path)
    assert len(c2.calls) == 3
    c3 = FakeClient(bad=())
    go(engine, c3, tmp_path, force=True)
    assert len(c3.calls) == 5


def test_single_game(engine, tmp_path):
    c = FakeClient(bad=())
    res, _ = go(engine, c, tmp_path, game="zzz")
    assert c.calls == ["zzz"] and res["ingested"] == 1
    with __import__("sqlalchemy.orm", fromlist=["Session"]).Session(engine) as db:
        assert db.query(Game).filter_by(espn_id="zzz").count() == 1


def test_season_order_current_first(engine, tmp_path):
    p = get_parser("nba")
    seasons = p.season_range(3, p.current_espn_year(date(2026, 10, 20)))
    assert seasons == sorted(seasons, reverse=True) and seasons[0] == 2027
    c = FakeClient(ids=("a",), bad=())
    _, lines = go(engine, c, tmp_path, seasons=[2025, 2024])
    heads = [l for l in lines if "events," in l]
    assert "2025" in heads[0] and "2024" in heads[1]


def test_nfl_enumeration_stops_at_first_empty_and_skips_pro_bowl():
    c = FakeClient()
    c.nfl_weeks = {(1, 1): ["p1"], (1, 2): ["p2"], (1, 3): ["p3"],
                   (2, 1): ["r1"], (3, 1): ["w1"], (3, 4): ["pb"], (3, 5): ["sb"]}
    evs = run(bf.enumerate_events(c, "nfl", 2024))
    assert [e.id for e in evs] == ["p1", "p2", "p3", "r1", "w1", "sb"] or \
        [e.id for e in evs] == ["p1", "p2", "p3", "r1", "w1"]
    assert "pb" not in [e.id for e in evs]
    assert (1, 4) in c.nfl_calls and (1, 5) not in c.nfl_calls
    # type 3 stops at empty week 2 (week 4/5 never reached)
    assert (3, 2) in c.nfl_calls and (3, 3) not in c.nfl_calls


def test_nba_enumeration_types():
    c = FakeClient()
    run(bf.enumerate_events(c, "nba", 2025))
    assert c.nba_types == [1, 2, 3]


def test_check_db_location(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive - X" / "repo"
    od.mkdir(parents=True)
    monkeypatch.chdir(od)
    with pytest.raises(bf.DbLocationError):
        bf.check_db_location("sqlite:///./x.db")
    with pytest.raises(bf.DbLocationError):
        bf.check_db_location(f"sqlite:///{od / 'y.db'}")
    assert bf.check_db_location("sqlite:///./x.db", allow=True)
    outside = "C:/Users/me/AppData/Local/nfl-live/a.db" if os.name == "nt" else "/home/me/.local/share/nfl-live/a.db"
    assert bf.check_db_location(f"sqlite:///{outside}") is not None
    assert bf.check_db_location("sqlite://") is None


def test_main_refuses_onedrive(tmp_path, monkeypatch):
    od = tmp_path / "OneDrive" / "r"
    od.mkdir(parents=True)
    monkeypatch.chdir(od)
    assert bf.main(["--sport", "nba", "--db-url", "sqlite:///./x.db"]) == 2


def _backfill_cli(*args):
    return bf.main(["--db-url", os.environ["DATABASE_URL"], *args])


def test_main_uses_migrated_postgres(monkeypatch, pg_session, tmp_path):
    async def fake_run(args, engine):
        assert engine.dialect.name == "postgresql"
        with engine.connect() as conn:
            from sqlalchemy import text
            assert conn.scalar(text("SELECT count(*) FROM games WHERE espn_id='cli_seed'")) == 1
        return {}
    pg_session.add(Game(espn_id="cli_seed", sport="nba", state="pre"))
    pg_session.commit()
    monkeypatch.setattr(bf, "_amain", fake_run)
    assert _backfill_cli("--sport", "nba", "--failures-file", str(tmp_path / "failures.json")) == 0
