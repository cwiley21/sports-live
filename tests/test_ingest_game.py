"""ingest_game / upsert_game_stub tests: migrated PostgreSQL, fake client, fixtures, no network."""
import asyncio
import copy
import json
from pathlib import Path

import pytest
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

import src.ingest.ingest as ing
from src.ingest.ingest import IngestError, ingest_game, upsert_game_stub
from src.ingest.sports import get_parser
from src.models import Game, Player, PlayerGameStat, PlayerStatus, TeamGameStat
from tests._pgdb import pg_engine

FIX = Path(__file__).parent / "fixtures" / "ingest"


def load(sport):
    return json.loads((FIX / f"{sport}_summary_final.json").read_text(encoding="utf-8"))


class FakeClient:
    def __init__(self, summary, league=None):
        self.summary = summary
        self.league = league
        self.fetches = 0

    async def get_summary(self, sport, espn_id):
        self.fetches += 1
        return self.summary

    async def league_team_ids(self, sport):
        if self.league is not None:
            return self.league
        pg = get_parser(sport).parse_game(self.summary)
        return {pg.home_team_id, pg.away_team_id}


@pytest.fixture
def db():
    eng = pg_engine()
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def run(coro):
    return asyncio.run(coro)


def counts(db):
    return tuple(db.query(m).count() for m in (Game, Player, PlayerGameStat, TeamGameStat))


def expected(sport, summary):
    p = get_parser(sport)
    lines = [l for l in p.parse_boxscore_players(summary) if l.typed or l.did_not_play]
    return len(lines), len(p.parse_team_stats(summary))


def mutate(summary, *, state=None, name=None, completed=None, season_type=None, week=None):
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
    if week is not None:
        s["header"]["week"] = week
    return s


SPORTS = ["nba", "nfl"]


@pytest.mark.parametrize("sport", SPORTS)
def test_first_ingest_counts_and_denormalized(db, sport):
    summ = load(sport)
    pg = get_parser(sport).parse_game(summ)
    n_lines, n_teams = expected(sport, summ)
    r = run(ingest_game(db, FakeClient(summ), sport, pg.espn_id))
    assert r.status == "ingested"
    assert (r.player_stats, r.team_stats) == (n_lines, n_teams == 2 and 2)
    assert db.query(PlayerGameStat).count() == n_lines
    assert db.query(Player).count() == n_lines
    assert db.query(TeamGameStat).count() == 2
    g = db.query(Game).one()
    assert g.box_ingested_at is not None and g.state == "post"
    for row in db.query(PlayerGameStat).all():
        assert (row.season, row.season_type, row.game_date, row.sport) == (pg.season, pg.season_type, pg.game_date, sport)
        if row.team_id == pg.home_team_id:
            assert (row.home_away, row.opponent_team_id, row.opponent_abbr) == ("home", pg.away_team_id, pg.away_abbr)
        else:
            assert (row.home_away, row.opponent_team_id, row.opponent_abbr) == ("away", pg.home_team_id, pg.home_abbr)
        assert row.raw_json is not None
    home = db.query(TeamGameStat).filter_by(team_id=pg.home_team_id).one()
    assert (home.points_for, home.points_against, home.opponent_team_id) == (pg.home_score, pg.away_score, pg.away_team_id)


@pytest.mark.parametrize("sport", SPORTS)
def test_second_ingest_skipped_and_force_no_duplicates(db, sport):
    summ = load(sport)
    eid = get_parser(sport).parse_game(summ).espn_id
    client = FakeClient(summ)
    run(ingest_game(db, client, sport, eid))
    before = counts(db)
    r = run(ingest_game(db, client, sport, eid))
    assert r.status == "skipped" and counts(db) == before and client.fetches == 1
    r = run(ingest_game(db, client, sport, eid, force=True))
    assert r.status == "ingested" and counts(db) == before
    assert r.players == 0  # players already existed
    dup = (
        db.query(PlayerGameStat.player_id, PlayerGameStat.game_id)
        .group_by(PlayerGameStat.player_id, PlayerGameStat.game_id)
        .having(func.count() > 1)
        .count()
    )
    assert dup == 0


def test_force_replaces_stat_values(db):
    summ = load("nba")
    eid = get_parser("nba").parse_game(summ).espn_id
    run(ingest_game(db, FakeClient(summ), "nba", eid))
    db.query(PlayerGameStat).update({"pts": 999})
    db.commit()
    run(ingest_game(db, FakeClient(summ), "nba", eid, force=True))
    assert db.query(PlayerGameStat).filter(PlayerGameStat.pts == 999).count() == 0


def test_dnp_row_stored_nba(db):
    summ = load("nba")
    run(ingest_game(db, FakeClient(summ), "nba", "x"))
    dnp = db.query(PlayerGameStat).filter(PlayerGameStat.did_not_play.is_(True)).all()
    assert dnp and all(r.pts is None and r.min is None for r in dnp)


def test_nfl_practice_squad_style_new_player_created(db):
    summ = load("nfl")
    run(ingest_game(db, FakeClient(summ), "nfl", "x"))
    p = db.query(Player).first()
    assert p.sport == "nfl" and p.current_team_id and p.search_name


@pytest.mark.parametrize("sport", SPORTS)
def test_not_final(db, sport):
    summ = mutate(load(sport), state="in", completed=False, name="STATUS_IN_PROGRESS")
    r = run(ingest_game(db, FakeClient(summ), sport, "x"))
    assert r.status == "not_final"
    g = db.query(Game).one()
    assert g.box_ingested_at is None and g.state == "in"
    assert counts(db)[1:] == (0, 0, 0)


@pytest.mark.parametrize("sport", SPORTS)
def test_preseason_ingested(db, sport):
    summ = mutate(load(sport), season_type=1)
    r = run(ingest_game(db, FakeClient(summ), sport, "x"))
    assert r.status == "ingested" and db.query(PlayerGameStat).count() > 0


@pytest.mark.parametrize("sport,stype,week", [("nfl", 3, 4), ("nba", 5, None)])
def test_excluded_event(db, sport, stype, week):
    summ = mutate(load(sport), season_type=stype, week=week)
    r = run(ingest_game(db, FakeClient(summ), sport, "x"))
    assert r.status == "excluded"
    g = db.query(Game).one()
    assert g.state == "excluded" and g.box_ingested_at is None
    assert counts(db)[1:] == (0, 0, 0)
    # terminal: not refetched
    c = FakeClient(summ)
    assert run(ingest_game(db, c, sport, g.espn_id)).status == "skipped" and c.fetches == 0


def test_postponed_and_canceled(db):
    base = load("nba")
    r = run(ingest_game(db, FakeClient(mutate(base, state="pre", completed=False, name="STATUS_POSTPONED")), "nba", "x"))
    assert r.status == "terminal" and db.query(Game).one().state == "postponed"
    db.query(Game).delete()
    db.commit()
    run(ingest_game(db, FakeClient(mutate(base, state="post", completed=False, name="STATUS_CANCELED")), "nba", "x"))
    assert db.query(Game).one().state == "canceled"


@pytest.mark.parametrize("term", ["postponed", "canceled", "stale", "excluded"])
def test_terminal_protection(db, term):
    summ = load("nba")
    pg = get_parser("nba").parse_game(summ)
    db.add(Game(espn_id=pg.espn_id, sport="nba", state=term))
    db.commit()
    c = FakeClient(summ)
    assert run(ingest_game(db, c, "nba", pg.espn_id)).status == "skipped" and c.fetches == 0
    assert db.query(Game).one().state == term
    assert run(ingest_game(db, c, "nba", pg.espn_id, force=True)).status == "ingested"
    g = db.query(Game).one()
    assert g.state == "post" and g.box_ingested_at is not None


@pytest.mark.parametrize("term", ["postponed", "canceled", "stale", "excluded"])
def test_stub_never_overwrites_terminal(db, term):
    db.add(Game(espn_id="g1", sport="nba", state=term, home_score=1))
    db.commit()
    g = upsert_game_stub(db, "nba", "g1", state="pre", home_score=None, away_score=5)
    assert g.state == term and g.home_score == 1 and g.away_score == 5


def test_stub_create_nonnull_and_include_event(db):
    g = upsert_game_stub(db, "nba", "g2", state="pre", season=2026, season_type=2, home_team_id="1")
    assert g.state == "pre" and g.home_team_id == "1"
    g = upsert_game_stub(db, "nba", "g2", season=None, home_team_id=None, away_team_id="2")
    assert g.season == 2026 and g.home_team_id == "1" and g.away_team_id == "2"
    g = upsert_game_stub(db, "nfl", "g3", state="pre", season_type=3, week=4)
    assert g.state == "excluded"
    g = upsert_game_stub(db, "nba", "g4", state="pre", season_type=5)
    assert g.state == "excluded"
    g = upsert_game_stub(db, "nfl", "g5", state="pre", season_type=3, week=3)
    assert g.state == "pre"


def test_non_league_side(db):
    summ = load("nba")
    pg = get_parser("nba").parse_game(summ)
    n_home = sum(1 for l in get_parser("nba").parse_boxscore_players(summ)
                 if l.team_id == pg.home_team_id and (l.typed or l.did_not_play))
    r = run(ingest_game(db, FakeClient(summ, league={pg.home_team_id}), "nba", pg.espn_id))
    assert r.status == "ingested"
    g = db.query(Game).one()
    assert (g.away_team_id, g.away_team_abbr, g.away_score) == (pg.away_team_id, pg.away_abbr, pg.away_score)
    assert db.query(PlayerGameStat).count() == n_home == db.query(Player).count()
    assert {r.team_id for r in db.query(PlayerGameStat)} == {pg.home_team_id}
    assert {r.opponent_team_id for r in db.query(PlayerGameStat)} == {pg.away_team_id}
    assert db.query(TeamGameStat).one().team_id == pg.home_team_id


def test_neither_side_league_stores_only_game(db):
    summ = load("nba")
    r = run(ingest_game(db, FakeClient(summ, league={"nope"}), "nba", "x"))
    assert r.status == "ingested" and counts(db) == (1, 0, 0, 0)


def test_existing_player_team_not_overwritten(db):
    summ = load("nba")
    lines = get_parser("nba").parse_boxscore_players(summ)
    l0 = next(l for l in lines if l.typed)
    db.add(Player(espn_id=l0.espn_player_id, sport="nba", name="Old", current_team_id="999", current_team_abbr="ZZZ"))
    db.commit()
    run(ingest_game(db, FakeClient(summ), "nba", "x"))
    p = db.query(Player).filter_by(espn_id=l0.espn_player_id).one()
    assert p.current_team_id == "999" and p.name == l0.name


def test_injuries_persisted_for_known_players(db):
    summ = load("nba")
    run(ingest_game(db, FakeClient(summ), "nba", "x"))
    inj = get_parser("nba").parse_summary_injuries(summ)
    known = {p.espn_id for p in db.query(Player)}
    n = len({i["athlete_id"] for i in inj if i["athlete_id"] in known})
    assert db.query(PlayerStatus).count() == n


def test_integrity_error_on_commit_returns_skipped(db, monkeypatch):
    summ = load("nba")
    real = Session.commit
    state = {"n": 0}

    def boom(self):
        state["n"] += 1
        if state["n"] == 1:
            raise IntegrityError("x", {}, Exception("dup"))
        return real(self)

    monkeypatch.setattr(Session, "commit", boom)
    r = run(ingest_game(db, FakeClient(summ), "nba", "x"))
    assert r.status == "skipped"
    monkeypatch.setattr(Session, "commit", real)
    assert counts(db) == (0, 0, 0, 0)


def test_mid_write_failure_rolls_back(db, monkeypatch):
    summ = load("nba")
    real = ing._insert_player_stat
    n = {"c": 0}

    def flaky(*a, **k):
        n["c"] += 1
        if n["c"] == 3:
            raise RuntimeError("boom")
        return real(*a, **k)

    monkeypatch.setattr(ing, "_insert_player_stat", flaky)
    with pytest.raises(IngestError) as ei:
        run(ingest_game(db, FakeClient(summ), "nba", "x"))
    assert ei.value.espn_id == "x"
    assert counts(db) == (0, 0, 0, 0)
