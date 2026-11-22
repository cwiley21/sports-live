"""seed_league(db) builds the deterministic mini league quickly and only once per test."""
import time
from collections import Counter
from datetime import timezone

from sqlalchemy import func, select

from src.models import Game, NflverseGame, NflversePlay, NflverseTeamGame
from tests.lab._league import (
    DEF_PASS_EPA, OFF_PASS_EPA, PASS_PLAYS, RUSH_PLAYS, TEAMS, seed_league,
)


def test_league_shape_and_speed(lab_db):
    started = time.perf_counter()
    league = seed_league(lab_db)
    assert time.perf_counter() - started < 1.0

    assert len(league.game_ids) == 12 and len(league.played_ids) == 10
    assert len(league.unplayed_ids) == 2 and all(g.startswith("2024_03_") for g in league.unplayed_ids)
    assert lab_db.scalar(select(func.count()).select_from(NflverseGame)) == 12
    assert lab_db.scalar(select(func.count()).select_from(Game)) == 12
    assert lab_db.scalar(select(func.count()).select_from(NflversePlay)) == 10 * 2 * (PASS_PLAYS + RUSH_PLAYS)
    assert lab_db.scalar(select(func.count()).select_from(NflverseTeamGame)) == 10 * 4


def test_every_team_plays_every_week_and_every_pair_meets(lab_db):
    league = seed_league(lab_db)
    pairs = set()
    for season in league.seasons:
        for week in league.weeks:
            games = [f for f in league.fixtures if f["season"] == season and f["week"] == week]
            assert Counter(t for f in games for t in (f["home"], f["away"])) == {t: 1 for t in TEAMS}
    for f in league.fixtures:
        pairs.add(frozenset((f["home"], f["away"])))
    assert len(pairs) == 6


def test_kickoffs_are_timezone_aware_sundays_at_1700_utc(lab_db):
    league = seed_league(lab_db)
    for game in lab_db.scalars(select(NflverseGame)):
        assert game.kickoff_utc.tzinfo is not None
        kickoff = game.kickoff_utc.astimezone(timezone.utc)
        assert (kickoff.weekday(), kickoff.hour, kickoff.minute) == (6, 17, 0)
        assert game.home_spread == -game.spread_line
        assert game.espn == league.espn[game.game_id]


def test_unplayed_game_has_no_scores_or_plays(lab_db):
    league = seed_league(lab_db)
    gid = league.unplayed_ids[0]
    game = lab_db.get(NflverseGame, gid)
    assert game.home_score is None and game.away_score is None
    espn = lab_db.scalars(select(Game).where(Game.espn_id == game.espn)).one()
    assert espn.state == "pre" and espn.home_score is None
    assert lab_db.scalar(select(func.count()).select_from(NflversePlay).where(NflversePlay.game_id == gid)) == 0


def test_play_epa_is_exactly_additive_and_team_rows_match(lab_db):
    seed_league(lab_db)
    play = lab_db.scalars(
        select(NflversePlay).where(NflversePlay.play_type == "pass").order_by(NflversePlay.game_id, NflversePlay.play_id)
    ).first()
    assert play.epa == round(OFF_PASS_EPA[play.posteam] + DEF_PASS_EPA[play.defteam], 6)
    off = lab_db.get(NflverseTeamGame, (play.game_id, play.posteam, "off"))
    plays = lab_db.scalars(
        select(NflversePlay).where(NflversePlay.game_id == play.game_id, NflversePlay.posteam == play.posteam)
    ).all()
    assert off.n_epa == len(plays) == PASS_PLAYS + RUSH_PLAYS
    assert abs(off.sum_epa - sum(p.epa for p in plays)) < 1e-4


def test_seed_is_idempotent_within_a_test(lab_db):
    seed_league(lab_db)
    seed_league(lab_db)
    assert lab_db.scalar(select(func.count()).select_from(NflverseGame)) == 12


def test_lab_client_reads_committed_seed(lab_db, lab_client):
    """The client opens its own sessions, so it sees the committed league (seed_league commits)."""
    seed_league(lab_db)
    assert lab_client.get("/openapi.json").status_code == 200
