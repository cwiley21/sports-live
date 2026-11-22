"""rebuild_season on the throwaway Postgres test database with hand-seeded ESPN rows.

Nothing here commits: the pg_session fixture rolls back, so each test starts clean.
"""
from datetime import datetime

import pytest
from sqlalchemy import func, select

from src.models import Game, Player, PlayerGameStat, TeamGameStat
from src.nba_analytics import rollup
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame

SEASON = 2026
_ids = {"player": 0}

# Team lines for the golden game (see tests/test_nba_derive.py for the arithmetic, calc v2):
# `tov` is the OFFICIAL total (ESPN totalTurnovers); the typed `turnovers` column is that minus
# `team_tov` (team turnovers), so the rollup must read the raw total to match stats.nba.com.
# A: poss = 90 + 0.44*20 - 1.07 * 10/(10+38) * 50 + 12 = 99.654167, pts = 2*40 + 10 + 15 = 105
# B: poss = 85 + 0.44*25 - 1.07 * 8/(8+37) * 47 + 14 = 101.059556, pts = 106
# game poss = (99.654167 + 101.059556) / 2 = 100.356861
LINE_A = dict(fga=90, fgm=40, fg3m=10, fta=20, ftm=15, tov=12, team_tov=1, oreb=10, dreb=37, pts=105)
LINE_B = dict(fga=85, fgm=38, fg3m=12, fta=25, ftm=18, tov=14, team_tov=2, oreb=8, dreb=38, pts=106)
GAME_POSS = (23917 / 240 + 113692 / 1125) / 2


def _team_row(game, team_id, opp_id, home_away, line, *, oreb="keep", dreb="keep", ttov="keep"):
    """oreb/dreb/ttov: "keep" = the line's value, None = key missing entirely, else a raw override."""
    stats = {"offensiveRebounds": str(line["oreb"]), "defensiveRebounds": str(line["dreb"]),
             "totalTurnovers": str(line["tov"])}
    for key, value in (("offensiveRebounds", oreb), ("defensiveRebounds", dreb), ("totalTurnovers", ttov)):
        if value is None:
            del stats[key]
        elif value != "keep":
            stats[key] = value
    return TeamGameStat(
        game_id=game.id, team_id=team_id, opponent_team_id=opp_id, home_away=home_away,
        sport="nba", season=game.season, season_type=game.season_type, game_date=game.game_date,
        points_for=line["pts"], fga=line["fga"], fgm=line["fgm"], fg3m=line["fg3m"],
        fta=line["fta"], ftm=line["ftm"], tov=line["tov"] - line.get("team_tov", 0),
        raw_json={"stats": stats},
    )


def _players(db, game, team_id, minutes, *, dnp=0):
    """One PlayerGameStat per entry in minutes (None = did not play)."""
    for mins in list(minutes) + [None] * dnp:
        _ids["player"] += 1
        player = Player(espn_id=f"p{_ids['player']}", sport="nba", name=f"Player {_ids['player']}")
        db.add(player)
        db.flush()
        db.add(PlayerGameStat(
            player_id=player.id, game_id=game.id, team_id=team_id, sport="nba",
            season=game.season, season_type=game.season_type, game_date=game.game_date,
            did_not_play=mins is None, min=mins,
            pts=6, fga=5, fgm=3, fg3m=1, fta=2, ftm=1, ast=2, tov=1,
        ))


def seed_game(db, espn_id, home="1", away="2", *, line_home=LINE_A, line_away=LINE_B,
              season=SEASON, season_type=2, completed=True, box=True, minutes=48,
              oreb_home="keep", oreb_away="keep", dreb_home="keep", dreb_away="keep",
              ttov_home="keep", ttov_away="keep", away_box=True, dnp=0):
    game = Game(
        espn_id=espn_id, sport="nba", season=season, season_type=season_type,
        game_date=datetime(2025, 11, 1), home_team_id=home, away_team_id=away,
        home_score=line_home["pts"], away_score=line_away["pts"], state="post",
        completed=completed, box_ingested_at=datetime(2025, 11, 2) if box else None,
    )
    db.add(game)
    db.flush()
    db.add(_team_row(game, home, away, "home", line_home, oreb=oreb_home, dreb=dreb_home, ttov=ttov_home))
    if away_box:
        db.add(_team_row(game, away, home, "away", line_away, oreb=oreb_away, dreb=dreb_away, ttov=ttov_away))
    _players(db, game, home, [minutes] * 5, dnp=dnp)
    _players(db, game, away, [minutes] * 5)
    db.flush()
    return game


def _team_rows(db):
    stmt = select(NbaTeamGame).execution_options(populate_existing=True)  # Core upserts do not refresh ORM objects
    return {(r.game_id, r.team_id): r for r in db.execute(stmt).scalars()}


def test_team_game_possessions(pg_session):
    db = pg_session
    g1 = seed_game(db, "g1")  # regulation: five players x 48 = 240
    g2 = seed_game(db, "g2", home="3", away="4", minutes=53)  # five players x 53 = 265 -> 1 OT
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["team_games"] == 4 and counts["player_games"] == 20
    assert counts["skipped_incomplete"] == 0 and counts["skipped_no_oreb"] == 0
    assert counts["skipped_no_dreb"] == 0

    rows = _team_rows(db)
    a, b = rows[(g1.id, "1")], rows[(g1.id, "2")]
    assert a.poss_game == pytest.approx(100.356861) and b.poss_game == a.poss_game  # symmetric
    assert (a.pts, a.opp_pts, b.pts, b.opp_pts) == (105, 106, 106, 105)
    assert (a.oreb, a.opp_oreb, b.oreb, b.opp_oreb) == (10, 8, 8, 10)
    # tov is the official TOTAL (typed 11 / 12 plus 1 / 2 team turnovers), not ESPN's typed count
    assert (a.fga, a.opp_fga, a.tov, a.opp_tov) == (90, 85, 12, 14)
    assert (b.tov, b.opp_tov) == (14, 12)
    assert (a.opp_team_id, b.opp_team_id) == ("2", "1")
    assert (a.is_home, b.is_home) == (True, False)
    assert (a.team_min, a.ot_periods, b.team_min, b.ot_periods) == (240, 0, 240, 0)
    assert a.calc_version == 2 and a.season == SEASON and a.season_type == 2

    ot = rows[(g2.id, "3")]
    assert (ot.team_min, ot.ot_periods) == (265, 1)
    assert rows[(g2.id, "4")].poss_game == ot.poss_game


def test_incomplete_and_ineligible_games_are_excluded(pg_session):
    db = pg_session
    ok = seed_game(db, "ok")
    seed_game(db, "no-opp-box", home="3", away="4", away_box=False)
    seed_game(db, "no-box", home="5", away="6", box=False)
    seed_game(db, "not-final", home="7", away="8", completed=False)
    seed_game(db, "preseason", home="9", away="10", season_type=1)
    seed_game(db, "other-season", home="11", away="12", season=SEASON - 1)
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["skipped_incomplete"] == 1  # only the game missing the opposing box row
    assert {k[0] for k in _team_rows(db)} == {ok.id}


def test_postseason_games_are_included(pg_session):
    db = pg_session
    g = seed_game(db, "playoff", season_type=3)
    rollup.rebuild_season(db, SEASON)
    assert {r.season_type for r in _team_rows(db).values()} == {3}
    assert {k[0] for k in _team_rows(db)} == {g.id}


@pytest.mark.parametrize("bad", [None, "", "n/a", "-3", "1.5"])
def test_missing_or_unparsable_oreb_is_skipped_not_zero(pg_session, bad):
    db = pg_session
    seed_game(db, "bad-oreb", oreb_home=bad)  # None = key missing; other values = junk
    good = seed_game(db, "fine", home="3", away="4")
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["skipped_no_oreb"] == 1  # one team row lacked it
    # the whole game is left out so the two rows never disagree on possessions
    assert {k[0] for k in _team_rows(db)} == {good.id}


@pytest.mark.parametrize("bad", [None, "", "n/a", "-3"])
def test_missing_or_unparsable_dreb_is_skipped_not_zero(pg_session, bad):
    db = pg_session
    seed_game(db, "bad-dreb", dreb_away=bad)  # the home team's possessions need the AWAY team's DREB
    good = seed_game(db, "fine", home="3", away="4")
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["skipped_no_dreb"] == 1 and counts["skipped_no_oreb"] == 0
    assert {k[0] for k in _team_rows(db)} == {good.id}


def test_total_turnovers_replace_typed_and_fall_back_when_absent(pg_session):
    db = pg_session
    full = seed_game(db, "total")  # typed 11 / 12, official totals 12 / 14
    old = seed_game(db, "no-total", home="3", away="4", ttov_home=None, ttov_away="")
    rollup.rebuild_season(db, SEASON)
    rows = _team_rows(db)
    assert (rows[(full.id, "1")].tov, rows[(full.id, "2")].tov) == (12, 14)
    # no usable totalTurnovers: keep the typed count (12 - 1 = 11 and 14 - 2 = 12), never 0
    assert (rows[(old.id, "3")].tov, rows[(old.id, "4")].tov) == (11, 12)
    # the possession number moves with it (one fewer turnover per side lowers poss by 1.5 on average)
    assert rows[(old.id, "3")].poss_game == pytest.approx(GAME_POSS - (1 + 2) / 2)


def test_team_tov_feeds_player_usage_denominator(pg_session):
    db = pg_session
    seed_game(db, "usage")
    rollup.rebuild_season(db, SEASON)
    sample = next(r for r in db.execute(select(NbaPlayerGame)).scalars() if r.team_id == "1")
    assert sample.team_tov == 12  # the official total, the same counter as nba_team_game.tov


def test_build_season_reads_only_and_matches_what_rebuild_stores(pg_session):
    db = pg_session
    g = seed_game(db, "pure")
    built = rollup.build_season(db, SEASON)
    assert db.scalar(select(func.count()).select_from(NbaTeamGame)) == 0  # nothing written
    assert {r["game_id"] for r in built["team_out"]} == {g.id} and len(built["player_out"]) == 10
    rollup.rebuild_season(db, SEASON)
    stored = {(k[1]): v.poss_game for k, v in _team_rows(db).items()}
    assert {r["team_id"]: r["poss_game"] for r in built["team_out"]} == stored


def test_zero_oreb_is_a_real_value(pg_session):
    db = pg_session
    line = dict(LINE_A, oreb=0)
    seed_game(db, "zero", line_home=line)
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["skipped_no_oreb"] == 0
    row = next(r for r in _team_rows(db).values() if r.team_id == "1")
    assert row.oreb == 0


def test_rerun_is_idempotent_and_picks_up_changed_stats(pg_session):
    db = pg_session
    g = seed_game(db, "again")
    rollup.rebuild_season(db, SEASON)
    first = {k: (v.pts, v.poss_game) for k, v in _team_rows(db).items()}
    n_team = db.scalar(select(func.count()).select_from(NbaTeamGame))
    n_player = db.scalar(select(func.count()).select_from(NbaPlayerGame))

    counts = rollup.rebuild_season(db, SEASON)  # unchanged ESPN data
    assert db.scalar(select(func.count()).select_from(NbaTeamGame)) == n_team
    assert db.scalar(select(func.count()).select_from(NbaPlayerGame)) == n_player
    assert {k: (v.pts, v.poss_game) for k, v in _team_rows(db).items()} == first
    assert counts["pruned_team_games"] == 0 and counts["pruned_player_games"] == 0

    # ESPN corrects a stat: the row is overwritten, not duplicated
    tgs = db.execute(select(TeamGameStat).where(TeamGameStat.game_id == g.id,
                                                TeamGameStat.team_id == "1")).scalar_one()
    tgs.points_for = 107
    db.flush()
    rollup.rebuild_season(db, SEASON)
    assert db.scalar(select(func.count()).select_from(NbaTeamGame)) == n_team
    rows = _team_rows(db)
    assert rows[(g.id, "1")].pts == 107 and rows[(g.id, "2")].opp_pts == 107


def test_game_that_becomes_ineligible_is_pruned(pg_session):
    db = pg_session
    keep = seed_game(db, "keep")
    drop = seed_game(db, "drop", home="3", away="4")
    rollup.rebuild_season(db, SEASON)
    assert {k[0] for k in _team_rows(db)} == {keep.id, drop.id}
    drop.completed = False
    db.flush()
    counts = rollup.rebuild_season(db, SEASON)
    assert {k[0] for k in _team_rows(db)} == {keep.id}
    assert counts["pruned_team_games"] == 2 and counts["pruned_player_games"] == 10
    assert db.scalar(select(func.count()).select_from(NbaPlayerGame)
                     .where(NbaPlayerGame.game_id == drop.id)) == 0


def test_empty_or_far_smaller_build_does_not_prune_the_season(pg_session):
    """WR-06: a transient gap in the ESPN data (re-ingest in flight) must not wipe the stored season."""
    db = pg_session
    games = [seed_game(db, f"s{i}", home=str(i + 1), away=str(i + 13)) for i in range(12)]  # 24 team rows
    rollup.rebuild_season(db, SEASON)
    n_team = db.scalar(select(func.count()).select_from(NbaTeamGame))
    n_player = db.scalar(select(func.count()).select_from(NbaPlayerGame))
    assert n_team == 24 and n_player > 0

    # 3 of 12 games momentarily ineligible: only 75% of the stored rows would survive -> nothing pruned
    for g in games[:3]:
        g.completed = False
    db.flush()
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["pruned_team_games"] == 0 and counts["pruned_player_games"] == 0
    assert counts["skipped_prune_team_games"] == 6 and counts["skipped_prune_player_games"] > 0
    assert db.scalar(select(func.count()).select_from(NbaTeamGame)) == n_team
    assert db.scalar(select(func.count()).select_from(NbaPlayerGame)) == n_player

    # the whole season looks empty: still nothing pruned, and the skip is reported
    for g in games:
        g.box_ingested_at = None
    db.flush()
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["team_games"] == 0 and counts["pruned_team_games"] == 0 and counts["skipped_prune_team_games"] == 24
    assert db.scalar(select(func.count()).select_from(NbaTeamGame)) == n_team

    # a healthy run afterwards (data back, one game genuinely gone: 22 of 24 rows = 92%) prunes normally
    for g in games:
        g.box_ingested_at = datetime(2025, 11, 2)
        g.completed = True
    games[0].completed = False
    db.flush()
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["pruned_team_games"] == 2 and counts["skipped_prune_team_games"] == 0
    assert db.scalar(select(func.count()).select_from(NbaTeamGame)) == 22


def test_player_rows_only_for_players_with_minutes(pg_session):
    db = pg_session
    g = seed_game(db, "dnp", dnp=3)  # three did-not-play rows on the home side
    # a zero-minute row and a did-not-play row that carries minutes must not appear either
    _players(db, g, "1", [0])
    db.flush()
    zero_player = db.execute(select(PlayerGameStat).where(PlayerGameStat.min == 0)).scalar_one()
    rollup.rebuild_season(db, SEASON)
    rows = list(db.execute(select(NbaPlayerGame)).scalars())
    assert len(rows) == 10  # 5 per side
    assert all(r.minutes > 0 for r in rows)
    assert zero_player.player_id not in {r.player_id for r in rows}
    sample = next(r for r in rows if r.team_id == "1")
    assert (sample.team_min, sample.team_fga, sample.team_fgm, sample.team_fta, sample.team_tov) == (
        240, 90, 40, 20, 12)
    away = next(r for r in rows if r.team_id == "2")
    assert (away.team_fga, away.team_fgm, away.team_fta, away.team_tov) == (85, 38, 25, 14)
    assert (sample.pts, sample.fga, sample.fgm, sample.fg3m, sample.fta, sample.ftm, sample.ast,
            sample.tov) == (6, 5, 3, 1, 2, 1, 2, 1)
    assert sample.calc_version == 2 and sample.season == SEASON and sample.season_type == 2


def test_teams_outside_the_reviewed_thirty_produce_no_rows(pg_session):
    db = pg_session
    seed_game(db, "all-star", home="9999", away="1")  # a special-event team id
    seed_game(db, "both-odd", home="9998", away="9997")
    counts = rollup.rebuild_season(db, SEASON)
    assert counts["team_games"] == 0 and counts["player_games"] == 0
    assert db.scalar(select(func.count()).select_from(NbaTeamGame)) == 0


def test_league_points_for_equals_points_against(pg_session):
    db = pg_session
    seed_game(db, "l1", home="1", away="2")
    seed_game(db, "l2", home="3", away="4", line_home=LINE_B, line_away=LINE_A, minutes=53)
    seed_game(db, "l3", home="5", away="6", line_home=dict(LINE_A, pts=99), line_away=dict(LINE_B, pts=120))
    rollup.rebuild_season(db, SEASON)
    pts, opp = db.execute(select(func.sum(NbaTeamGame.pts), func.sum(NbaTeamGame.opp_pts))).one()
    assert pts == opp and pts > 0


def test_rebuild_seasons_runs_each_season(pg_session):
    db = pg_session
    seed_game(db, "s26")
    seed_game(db, "s25", home="3", away="4", season=SEASON - 1)
    out = rollup.rebuild_seasons(db, [SEASON - 1, SEASON])
    assert set(out) == {SEASON - 1, SEASON}
    assert out[SEASON]["team_games"] == 2 and out[SEASON - 1]["team_games"] == 2
