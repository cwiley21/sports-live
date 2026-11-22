"""Walk-forward folds train only on the past and never shuffle (R-11, D-14)."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.lab.walk_forward import walk_forward_folds


def _games(seasons=(2022, 2023, 2024), weeks=(1, 2, 3, 4)) -> pd.DataFrame:
    """Three games per week: a Thursday game, and two Sunday games that kick off at the same minute."""
    rows = []
    for s in seasons:
        start = datetime(s, 9, 8, 0, 20, tzinfo=timezone.utc)  # a Thursday-night kickoff
        for w in weeks:
            thursday = start + timedelta(days=7 * (w - 1))
            sunday = thursday + timedelta(days=3, hours=17)
            rows += [
                {"season": s, "week": w, "kickoff_utc": thursday},
                {"season": s, "week": w, "kickoff_utc": sunday},
                {"season": s, "week": w, "kickoff_utc": sunday},
            ]
    # deliberately out of order: the generator must not depend on input order
    return pd.DataFrame(rows).sample(frac=1.0, random_state=7).reset_index(drop=True)


def test_every_fold_trains_strictly_before_its_first_kickoff():
    games = _games()
    folds = list(walk_forward_folds(games, 2023))
    assert folds
    kick = games["kickoff_utc"]
    for f in folds:
        assert kick.iloc[f.test_idx].min() == f.cutoff
        if len(f.train_idx):
            assert kick.iloc[f.train_idx].max() < kick.iloc[f.test_idx].min() == f.cutoff
        assert set(f.train_idx).isdisjoint(set(f.test_idx))


def test_a_game_at_the_cutoff_is_not_in_train():
    games = _games()
    for f in walk_forward_folds(games, 2023):
        at_cutoff = games.index[games["kickoff_utc"] == f.cutoff]
        assert not set(at_cutoff) & set(f.train_idx)
        assert set(at_cutoff) <= set(f.test_idx) | set(games.index[games["kickoff_utc"] == f.cutoff])


def test_same_week_thursday_game_is_not_training_data_for_that_weeks_sunday():
    games = _games()
    f = next(iter(walk_forward_folds(games, 2023)))
    # the fold's test block is the whole (season, week) block, Thursday included, and none of it trains
    block = games[(games["season"] == f.season) & (games["week"] == f.week)].index
    assert set(block) == set(f.test_idx)
    assert not set(block) & set(f.train_idx)


def test_folds_are_chronological_and_cover_each_block_once():
    games = _games()
    folds = list(walk_forward_folds(games, 2022))
    cutoffs = [f.cutoff for f in folds]
    assert cutoffs == sorted(cutoffs)
    assert [(f.season, f.week) for f in folds] == sorted({(f.season, f.week) for f in folds})
    covered = sorted(i for f in folds for i in f.test_idx)
    assert covered == list(range(len(games)))  # every game is tested exactly once


def test_first_test_season_skips_earlier_blocks_but_still_trains_on_them():
    games = _games()
    folds = list(walk_forward_folds(games, 2024))
    assert {f.season for f in folds} == {2024}
    first = folds[0]
    seasons_in_train = set(games["season"].iloc[first.train_idx])
    assert seasons_in_train == {2022, 2023}  # earlier seasons are never tested but always train


def test_last_season_caps_the_test_period_only():
    games = _games()
    folds = list(walk_forward_folds(games, 2022, last_season=2023))
    assert {f.season for f in folds} == {2022, 2023}


def test_null_kickoff_raises_instead_of_guessing():
    games = _games()
    games.loc[3, "kickoff_utc"] = pd.NaT
    with pytest.raises(ValueError, match="kickoff"):
        list(walk_forward_folds(games, 2023))


def test_season_type_limits_tested_blocks_only():
    games = _games(seasons=(2023,))
    games["season_type"] = "REG"
    games.loc[games["week"] == 4, "season_type"] = "POST"
    tested = {(f.season, f.week) for f in walk_forward_folds(games, 2023)}
    assert tested == {(2023, 1), (2023, 2), (2023, 3)}
    last = list(walk_forward_folds(games, 2023, season_type="POST"))[0]
    assert len(last.train_idx) > 0  # the regular-season weeks before it still train
