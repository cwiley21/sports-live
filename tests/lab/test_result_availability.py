"""A game's result counts only once the game can have finished, not merely once it has kicked off (CR-01).

`as_of` is 60 minutes before a target's kickoff, so a game that kicked off between a few hours before as_of
and the target's kickoff is still in progress, or just ended, at as_of. These tests overlap games on purpose
(real NFL teams never play twice in a few hours; the overlap is how the rule is exercised) and check that:
* Elo and rolling EPA ignore such a game, and a poisoned score or EPA in it moves nothing;
* the same game, played early enough to be finished, does count (so the tests can fail);
* the weekly rating fit, the walk-forward training rows and the live pipeline cut at the same bound.
"""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text

from src.lab.availability import RESULT_LAG, training_bound
from src.lab.baselines.elo import ELO_HFA
from src.lab.pregame.build import build_pregame_features
from src.lab.ratings import store
from src.lab.walk_forward import walk_forward_folds
from tests.lab._league import kickoff_for, seed_league
from tests.lab._pregame_helpers import add_game, add_stats

TARGET_KICK = datetime(2024, 10, 20, 17, 0, tzinfo=timezone.utc)
AS_OF = TARGET_KICK - timedelta(minutes=60)


def build(db, gid, keys):
    db.commit()
    features, prov = build_pregame_features(db, game_ids=[gid], feature_keys=keys)
    return features.loc[gid], prov.loc[gid]


# ---------------------------------------------------------------------------
# Elo
# ---------------------------------------------------------------------------

def elo_case(db, earlier_kick, earlier_home_score=40):
    """AAA beat ZZZ at `earlier_kick`; AAA then hosts BBB at TARGET_KICK."""
    add_game(db, "2024_06_ZZZ_AAA", 2024, 6, "AAA", "ZZZ", earlier_kick,
             home_score=earlier_home_score, away_score=0)
    add_game(db, "2024_07_BBB_AAA", 2024, 7, "AAA", "BBB", TARGET_KICK)
    return "2024_07_BBB_AAA"


def test_elo_ignores_a_game_still_in_progress_at_as_of(lab_db):
    gid = elo_case(lab_db, TARGET_KICK - timedelta(minutes=30))  # kicked off after as_of, before the target
    row, prov = build(lab_db, gid, ["elo_diff"])
    assert row["elo_diff"] == pytest.approx(ELO_HFA)  # both teams still 1500: the 40-0 result is not known
    assert pd.isna(prov["elo_diff"])


def test_elo_ignores_a_game_that_kicked_off_before_as_of_but_has_not_finished(lab_db):
    gid = elo_case(lab_db, AS_OF - timedelta(hours=2))  # 2 hours into the game at as_of
    row, prov = build(lab_db, gid, ["elo_diff"])
    assert row["elo_diff"] == pytest.approx(ELO_HFA)
    assert pd.isna(prov["elo_diff"])


def test_elo_uses_the_same_game_once_it_has_finished(lab_db):
    earlier = AS_OF - RESULT_LAG - timedelta(minutes=1)
    gid = elo_case(lab_db, earlier)
    row, prov = build(lab_db, gid, ["elo_diff"])
    assert row["elo_diff"] > ELO_HFA + 5  # AAA won 40-0, so its rating rose
    assert prov["elo_diff"] == pd.Timestamp(earlier)
    assert prov["elo_diff"] < pd.Timestamp(AS_OF)


def test_poisoning_an_in_flight_games_score_does_not_move_elo(lab_db):
    gid = elo_case(lab_db, TARGET_KICK - timedelta(minutes=30), earlier_home_score=3)
    before, _ = build(lab_db, gid, ["elo_diff"])
    lab_db.execute(text("UPDATE nflverse_games SET home_score = 60, away_score = 0 WHERE game_id = '2024_06_ZZZ_AAA'"))
    after, _ = build(lab_db, gid, ["elo_diff"])
    assert before["elo_diff"] == after["elo_diff"]


def test_an_in_flight_game_of_a_third_team_does_not_change_the_replay(lab_db):
    """Other teams' unfinished games are irrelevant: the earlier finished game still counts."""
    finished = AS_OF - timedelta(days=3)
    add_game(lab_db, "2024_05_ZZZ_AAA", 2024, 5, "AAA", "ZZZ", finished, home_score=30, away_score=10)
    add_game(lab_db, "2024_07_YYY_XXX", 2024, 7, "XXX", "YYY", TARGET_KICK - timedelta(minutes=30),
             home_score=50, away_score=0)
    gid = "2024_07_BBB_AAA"
    add_game(lab_db, gid, 2024, 7, "AAA", "BBB", TARGET_KICK)
    row, prov = build(lab_db, gid, ["elo_diff"])
    assert row["elo_diff"] > ELO_HFA + 5
    assert prov["elo_diff"] == pd.Timestamp(finished)


# ---------------------------------------------------------------------------
# Rolling EPA
# ---------------------------------------------------------------------------

def rolling_history(db):
    """AAA and ZZZ each have three finished games a week apart, then a fourth game `GARBAGE` kicks off later."""
    for week in (1, 2, 3):
        gid = f"2024_{week:02d}_ZZZ_AAA"
        add_game(db, gid, 2024, week, "AAA", "ZZZ", home_score=24, away_score=17)
        add_stats(db, gid, "AAA", "ZZZ", 2024, week, off=(10.0, 100), deff=(10.0, 100))
        add_stats(db, gid, "ZZZ", "AAA", 2024, week, off=(0.0, 100), deff=(0.0, 100))


def garbage_game(db, kick):
    gid = "2024_06_ZZZ_AAA"
    add_game(db, gid, 2024, 6, "AAA", "ZZZ", kick, home_score=24, away_score=17)
    add_stats(db, gid, "AAA", "ZZZ", 2024, 6, off=(900.0, 100), deff=(900.0, 100))
    add_stats(db, gid, "ZZZ", "AAA", 2024, 6, off=(-900.0, 100), deff=(-900.0, 100))


ROLL = ["roll_off_epa_l5_diff", "roll_def_epa_l5_diff"]


def test_rolling_ignores_a_game_still_in_progress_at_as_of(lab_db):
    rolling_history(lab_db)
    gid = "2024_07_ZZZ_AAA"
    add_game(lab_db, gid, 2024, 7, "AAA", "ZZZ", TARGET_KICK)
    clean, clean_prov = build(lab_db, gid, ROLL)
    garbage_game(lab_db, AS_OF - timedelta(hours=2))  # kicked off before as_of, unfinished at as_of
    poisoned, prov = build(lab_db, gid, ROLL)
    pd.testing.assert_series_equal(clean, poisoned)
    pd.testing.assert_series_equal(clean_prov, prov)
    assert clean["roll_off_epa_l5_diff"] == pytest.approx(0.1 - 0.0)


def test_rolling_uses_the_same_game_once_it_has_finished(lab_db):
    rolling_history(lab_db)
    gid = "2024_07_ZZZ_AAA"
    add_game(lab_db, gid, 2024, 7, "AAA", "ZZZ", TARGET_KICK)
    clean, _ = build(lab_db, gid, ROLL)
    earlier = AS_OF - RESULT_LAG - timedelta(minutes=1)
    garbage_game(lab_db, earlier)
    after, prov = build(lab_db, gid, ROLL)
    assert after["roll_off_epa_l5_diff"] > clean["roll_off_epa_l5_diff"] + 1.0
    assert prov["roll_off_epa_l5_diff"] == pd.Timestamp(earlier) < pd.Timestamp(AS_OF)


# ---------------------------------------------------------------------------
# Training bound: rating fits, walk-forward rows
# ---------------------------------------------------------------------------

def test_training_bound_is_the_cutoff_minus_the_lead_and_the_result_lag():
    cutoff = datetime(2024, 10, 20, 17, 0, tzinfo=timezone.utc)
    assert training_bound(cutoff) == cutoff - timedelta(minutes=60) - RESULT_LAG


def _move_week2_game(db, kick):
    db.execute(text("UPDATE nflverse_games SET kickoff_utc = :k WHERE game_id = '2024_02_CCC_AAA'"), {"k": kick})
    db.commit()


def test_weekly_fit_leaves_out_a_game_that_was_still_being_played(lab_db):
    seed_league(lab_db)
    cutoff = kickoff_for(2024, 3)
    _move_week2_game(lab_db, cutoff - timedelta(hours=2))  # overlaps the week's first prediction
    fit_id = store.ensure_fit(lab_db, 2024, 3, alpha=1.0, min_plays=100)
    assert lab_db.get(store.RatingFit, fit_id).n_games == 9  # 10 with the game, 9 without it
    assert lab_db.get(store.RatingFit, fit_id).cutoff_utc == cutoff  # the stored cutoff is still the week's
    # the cache check applies the same bound, so it does not keep refitting
    assert store.ensure_fit(lab_db, 2024, 3, alpha=1.0, min_plays=100) == fit_id


def test_weekly_fit_keeps_the_same_game_once_it_has_finished(lab_db):
    seed_league(lab_db)
    cutoff = kickoff_for(2024, 3)
    _move_week2_game(lab_db, training_bound(cutoff) - timedelta(minutes=1))
    fit_id = store.ensure_fit(lab_db, 2024, 3, alpha=1.0, min_plays=100)
    assert lab_db.get(store.RatingFit, fit_id).n_games == 10


def test_walk_forward_training_rows_exclude_a_game_that_was_not_finished():
    first = datetime(2024, 10, 20, 17, 0, tzinfo=timezone.utc)
    games = pd.DataFrame({
        "season": [2024, 2024, 2024, 2024],
        "week": [1, 1, 2, 2],
        "kickoff_utc": [first - timedelta(days=7), first - timedelta(hours=3),   # week 1: finished / in progress
                        first, first + timedelta(hours=3)],                     # week 2 (the test week)
    })
    fold = next(f for f in walk_forward_folds(games, 2024) if f.week == 2)
    assert list(fold.test_idx) == [2, 3]
    # game 1 (kicked off 3 hours before the week's first game) is still unfinished at its first prediction
    assert list(fold.train_idx) == [0]
    assert np.all(games["kickoff_utc"].iloc[fold.train_idx] < training_bound(fold.cutoff))


def test_live_pipeline_fit_uses_the_same_training_bound(monkeypatch):
    from src.lab import live
    from src.lab.defaults import DEFAULT_MODELS

    model = DEFAULT_MODELS["nfl_gw_logit_perf"]
    cutoff = datetime(2024, 10, 20, 17, 0, tzinfo=timezone.utc)
    kicks = [cutoff - timedelta(days=14), cutoff - timedelta(days=7), cutoff - timedelta(hours=3)]
    train = pd.DataFrame({"game_id": ["g1", "g2", "g3"], "kickoff_utc": pd.to_datetime(kicks, utc=True),
                          "season": 2024, "y": [0, 1, 1]})
    ids = ["g1", "g2", "g3", "target"]
    feats = pd.DataFrame(0.0, index=ids, columns=list(model.feature_keys))
    seen = {}

    def fake_fit(_model, X, y, train_idx, test_idx):
        seen["n_train"] = len(train_idx)
        return np.full(len(test_idx), 0.5), {"coefficients": [], "intercept": 0.0}

    monkeypatch.setattr(live.predict, "fit_predict_pipeline", fake_fit)
    result = live._fit_pipeline_for_week(model, feats, train, (2024, 7), cutoff, ["target"], min_train_rows=1)
    assert seen["n_train"] == 2  # g3 kicked off 3 hours before the week's first game: not finished yet
    assert result is not None and result[1]["train_max_kickoff"] == kicks[1].isoformat()
