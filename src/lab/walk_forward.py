"""Walk-forward folds by (season, week): the only honest evaluation order for sports data (R-11, D-14).

Learner notes
-------------
* Walk-forward means: for each week W in the test period, train on everything that happened BEFORE W's
  first kickoff, predict W, then move on to W+1 (which now also trains on W). Shuffled or random splits
  would let a model learn from next Sunday while it predicts this Sunday, which makes any backtest look
  better than the real thing.
* The cutoff of a fold is the minimum kickoff in its week. "Strictly before" matters: a game that kicks off
  at the cutoff itself is not in the training set, and a Thursday game of the same week is not either
  (the stored rating fits use the same cutoff, so features and training rows agree).
* Training rows must also be FINISHED when the week's first prediction is made (CR-01): a row needs
  `kickoff < training_bound(cutoff)`, the cutoff minus the feature lead and the result lag
  (src/lab/availability.py). With real weekly schedules this changes nothing; it only removes a game that
  was still being played, or whose result was not yet known, at the earliest prediction of the week.
* Folds hold POSITIONS into the `games` frame (0 .. n-1), not labels, so callers can use `iloc`.

`games` needs season, week and a tz-aware kickoff_utc per row. A row without a kickoff raises: a game
whose time is unknown cannot be placed before or after anything, and guessing would hide a leak.
No shuffling or random numbers appear anywhere in this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Optional

import numpy as np
import pandas as pd

from src.lab.availability import training_bound


@dataclass(frozen=True)
class Fold:
    season: int
    week: int
    cutoff: pd.Timestamp       # the block's first kickoff; every training row finished before training_bound(cutoff)
    train_idx: np.ndarray      # positions in `games`
    test_idx: np.ndarray       # positions in `games` (the (season, week) block)


def walk_forward_folds(games: pd.DataFrame, first_test_season: int, last_season: Optional[int] = None, *,
                       season_type: str = "REG") -> Iterator[Fold]:
    """Yield one Fold per (season, week) block with first_test_season <= season <= last_season.

    Blocks are produced in chronological order of their first kickoff. Earlier blocks (including seasons
    before `first_test_season`) are never test blocks but always count as training rows. When `games` has a
    `season_type` column only blocks of that type are tested; every row stays eligible for training.
    """
    for column in ("season", "week", "kickoff_utc"):
        if column not in games.columns:
            raise ValueError(f"games needs a {column!r} column")
    if games["kickoff_utc"].isna().any():
        raise ValueError("games with null kickoff_utc cannot be placed in time; fix the data, do not guess")
    if games["week"].isna().any():
        raise ValueError("games with null week cannot be grouped into folds")

    kick = pd.to_datetime(games["kickoff_utc"], utc=True)
    season = games["season"].to_numpy()
    week = games["week"].to_numpy()
    in_scope = np.ones(len(games), dtype=bool)
    if "season_type" in games.columns:
        in_scope = (games["season_type"] == season_type).to_numpy()

    frame = pd.DataFrame({"season": season, "week": week, "kick": kick.reset_index(drop=True), "pos": np.arange(len(games)),
                          "scope": in_scope})
    blocks = []
    for (s, w), block in frame.groupby(["season", "week"], sort=False):
        if s < first_test_season or (last_season is not None and s > last_season):
            continue
        tested = block[block["scope"]]
        if tested.empty:
            continue
        blocks.append((tested["kick"].min(), int(s), int(w), tested["pos"].to_numpy()))
    blocks.sort(key=lambda b: (b[0], b[1], b[2]))

    kick = kick.reset_index(drop=True)
    for cutoff, s, w, test_idx in blocks:
        train_idx = np.flatnonzero((kick < training_bound(cutoff)).to_numpy())
        yield Fold(season=s, week=w, cutoff=cutoff,
                   train_idx=train_idx, test_idx=np.sort(test_idx))
