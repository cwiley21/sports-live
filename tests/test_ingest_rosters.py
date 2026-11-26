"""Roster/status refresh tests: fake client, in-memory DB, fixtures, no network."""
import asyncio
import copy
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from src.ingest import rosters
from src.ingest.espn_client import IngestFetchError
from src.ingest.rosters import (refresh_all_rosters, refresh_rosters_for_upcoming_games,
                                refresh_team_roster)
from src.models import Game, Player, PlayerGameStat, PlayerStatus

FIX = Path(__file__).parent / "fixtures" / "ingest"
NBA = json.loads((FIX / "nba_roster.json").read_text(encoding="utf-8"))
NFL = json.loads((FIX / "nfl_roster.json").read_text(encoding="utf-8"))


def run(c):
    return asyncio.run(c)


def sub(base, lo, hi):
    d = copy.deepcopy(base)
    d["athletes"] = d["athletes"][lo:hi]
    return d


class FakeClient:
    def __init__(self, rosters, summaries=None):
        self.rosters = rosters
        self.summaries = summaries or {}
        self.roster_calls = []
        self.summary_calls = []

    async def list_teams(self, sport):
        return [{"id": t, "abbreviation": f"T{t}"} for t in self.rosters]

    async def get_roster(self, sport, team_id):
        self.roster_calls.append(team_id)
        r = self.rosters[team_id]
        if isinstance(r, Exception):
            raise r
        return r

    async def get_summary(self, sport, eid):
        self.summary_calls.append(eid)
        return self.summaries[eid]


@pytest.fixture
def factory(pg_db_engine):
    return sessionmaker(bind=pg_db_engine)


def ids(factory, sport="nba"):
    s = factory()
    try:
        return {p.espn_id: p for p in s.query(Player).filter(Player.sport == sport).all()}
    finally:
        s.close()


def test_rookie_and_one_status_row_idempotent(factory):
    c = FakeClient({"1": sub(NBA, 0, 5)})
    run(refresh_all_rosters(factory, c, "nba"))
    run(refresh_all_rosters(factory, c, "nba"))
    s = factory()
    assert s.query(Player).count() == 5
    assert s.query(PlayerStatus).count() == 5
    assert s.query(PlayerGameStat).count() == 0  # players with 0 games exist


def test_ir_status(factory):
    c = FakeClient({"1": NFL})
    run(refresh_all_rosters(factory, c, "nfl"))
    s = factory()
    assert s.query(PlayerStatus).filter(PlayerStatus.roster_status == "ir").count() >= 1


def test_trade_updates_team_not_history(factory):
    c = FakeClient({"1": sub(NBA, 0, 3), "2": sub(NBA, 3, 6)})
    run(refresh_all_rosters(factory, c, "nba"))
    s = factory()
    pid = s.query(Player).filter(Player.current_team_id == "1").first()
    g = Game(espn_id="g1", sport="nba", state="post")
    s.add(g)
    s.flush()
    s.add(PlayerGameStat(player_id=pid.id, game_id=g.id, team_id="1", sport="nba"))
    s.commit()
    espn = pid.espn_id
    s.close()
    moved = copy.deepcopy(NBA)
    c2 = FakeClient({"1": sub(NBA, 1, 3), "2": {**moved, "athletes": moved["athletes"][3:6] + moved["athletes"][0:1]}})
    run(refresh_all_rosters(factory, c2, "nba"))
    s = factory()
    p = s.query(Player).filter(Player.espn_id == espn).one()
    assert p.current_team_id == "2"
    assert s.query(PlayerGameStat).one().team_id == "1"


def test_missing_from_all_rosters_becomes_free_agent(factory):
    run(refresh_all_rosters(factory, FakeClient({"1": sub(NBA, 0, 4)}), "nba"))
    run(refresh_all_rosters(factory, FakeClient({"1": sub(NBA, 0, 3)}), "nba"))
    s = factory()
    gone = s.query(Player).filter(Player.current_team_id.is_(None)).all()
    assert len(gone) == 1
    assert s.get(PlayerStatus, gone[0].id).roster_status == "free_agent"


def test_failed_team_isolated(factory):
    run(refresh_all_rosters(factory, FakeClient({"1": sub(NBA, 0, 3), "2": sub(NBA, 3, 6)}), "nba"))
    c = FakeClient({"1": sub(NBA, 0, 2), "2": IngestFetchError("u", 500, "boom")})
    r = run(refresh_all_rosters(factory, c, "nba"))
    assert r.teams_failed == 1
    s = factory()
    t2 = s.query(Player).filter(Player.current_team_id == "2").all()
    assert len(t2) == 3
    assert all(s.get(PlayerStatus, p.id).roster_status != "free_agent" for p in t2)
    free = s.query(Player).filter(Player.current_team_id.is_(None)).all()
    assert len(free) == 1  # the team-1 player dropped from a successful fetch


def test_practice_squad_no_new_row_but_existing_updated(factory):
    parsed = rosters.get_parser("nfl").parse_roster(NFL, "1", "AAA")
    ps = [e for e in parsed if e.on_practice_squad]
    assert ps
    run(refresh_all_rosters(factory, FakeClient({"1": NFL}), "nfl"))
    s = factory()
    n_ps = s.query(Player).filter(Player.espn_id.in_([e.espn_player_id for e in ps])).count()
    assert n_ps == 0  # none created
    total = s.query(Player).count()
    # pre-existing player who is on the practice squad: row updated, not freed
    s.add(Player(espn_id=ps[0].espn_player_id, sport="nfl", current_team_id="9", current_team_abbr="OLD"))
    s.commit()
    s.close()
    run(refresh_all_rosters(factory, FakeClient({"1": NFL}), "nfl"))
    s = factory()
    p = s.query(Player).filter(Player.espn_id == ps[0].espn_player_id).one()
    assert p.current_team_id == "1"
    assert s.query(Player).count() == total + 1
    assert s.get(PlayerStatus, p.id).roster_status != "free_agent"


def _game(factory, eid, start, home="1", away="2"):
    s = factory()
    s.add(Game(espn_id=eid, sport="nba", state="pre", game_date=start, home_team_id=home,
               home_team_abbr="H", away_team_id=away, away_team_abbr="A"))
    s.commit()
    s.close()


def test_upcoming_refresh_sets_detail_and_dedupes(factory):
    now = datetime(2026, 10, 20, 12, 0)
    r1, r2, r3 = sub(NBA, 0, 3), sub(NBA, 3, 6), sub(NBA, 6, 9)
    c = FakeClient({"1": r1, "2": r2, "3": r3})
    run(refresh_all_rosters(factory, c, "nba", now=now))  # no games yet
    _game(factory, "e1", now + timedelta(hours=1), "1", "2")
    _game(factory, "e2", now + timedelta(hours=1), "1", "2")
    pid1 = rosters.get_parser("nba").parse_roster(r1, "1", "T1")[0].espn_player_id
    pid3 = rosters.get_parser("nba").parse_roster(r3, "3", "T3")[0].espn_player_id
    summ = {"injuries": [{"team": {"id": "1"}, "injuries": [
        {"athlete": {"id": pid1}, "status": "Out",
         "details": {"detail": "Knee", "returnDate": "Oct 30"}}]}]}
    c.summaries = {"e1": summ, "e2": summ}
    c.roster_calls.clear()
    n = run(refresh_rosters_for_upcoming_games(factory, c, now))
    assert n == 2 and sorted(c.roster_calls) == ["1", "2"]
    ps = {p.espn_id: p for p in ids(factory).values()}
    s = factory()
    st = s.get(PlayerStatus, ps[pid1].id)
    assert (st.injury_detail, st.expected_return) == ("Knee", "Oct 30")
    st3 = s.get(PlayerStatus, ps[pid3].id)
    assert st3.injury_detail is None and st3.expected_return is None


def test_cli_entry_runs_sweep(tmp_path, monkeypatch, capsys):
    import src.ingest.espn_client as ec
    client = FakeClient({"1": sub(NBA, 0, 2)})

    class Ctx:
        async def __aenter__(self):
            return client

        async def __aexit__(self, *a):
            return None

    monkeypatch.setattr(ec, "EspnIngestClient", lambda: Ctx())
    assert _roster_cli("--sport", "nba") == 0
    assert "players upserted=2" in capsys.readouterr().out


def _roster_cli(*args):
    # Credentials stay outside pytest's rewritten assertions.
    return rosters.main(["--db-url", os.environ["DATABASE_URL"], *args])


def test_parse_athlete_bio_display_dob():
    from datetime import date
    from src.ingest.rosters import parse_athlete_bio
    assert parse_athlete_bio({"athlete": {"dateOfBirth": None, "displayDOB": "28/2/1999"}})["birth_date"] == date(1999, 2, 28)
    assert parse_athlete_bio({"dateOfBirth": "1999-02-28T08:00Z"})["birth_date"] == date(1999, 2, 28)
    assert parse_athlete_bio({"displayDOB": "garbage"})["birth_date"] is None
    assert parse_athlete_bio({"displayDOB": "3/12/1999"})["birth_date"] is None
    assert parse_athlete_bio({})["birth_date"] is None


def test_roster_fills_null_birth_date_without_overwriting(factory):
    from datetime import date
    c = FakeClient({"1": sub(NBA, 0, 3)})
    run(refresh_all_rosters(factory, c, "nba", bios=False))
    s = factory()
    rows = s.query(Player).order_by(Player.id).all()
    assert all(p.birth_date is not None for p in rows)
    keep, blank = rows[0], rows[1]
    fixture_dob = blank.birth_date
    keep.birth_date = date(1900, 1, 1)
    blank.birth_date = None
    keep_id, blank_id = keep.espn_id, blank.espn_id
    s.commit()
    s.close()
    run(refresh_all_rosters(factory, c, "nba", bios=False))
    s = factory()
    got = {p.espn_id: p.birth_date for p in s.query(Player).all()}
    assert got[keep_id] == date(1900, 1, 1)
    assert got[blank_id] == fixture_dob


def test_stale_bios_hold_no_transaction_across_fetch(factory):
    """The engine kills sessions idle in a transaction; the bio fetch must not hold one open."""
    c = FakeClient({"1": sub(NBA, 0, 3)})
    run(refresh_all_rosters(factory, c, "nba", bios=False))
    seen = []

    async def get_athlete(sport, espn_id):
        seen.append(db.in_transaction())
        await asyncio.sleep(0)
        return {"athlete": {"dateOfBirth": "1999-02-28T08:00Z", "weight": 200}}

    c.get_athlete = get_athlete
    db = factory()
    try:
        n = run(rosters.refresh_stale_bios(db, c, "nba", "1"))
    finally:
        db.close()
    assert n == 3 and seen and not any(seen)
    with factory() as s:
        rows = s.query(Player).filter(Player.sport == "nba").all()
        assert all(p.bio_fetched_at is not None and p.weight_lb == 200 for p in rows)
