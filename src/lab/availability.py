"""When is a game's result knowable? One definition for features, rating fits and walk-forward training (CR-01).

A game that kicked off before a prediction's `as_of` is not necessarily FINISHED at `as_of`: a 1:00 pm game
is still being played at 3:25 pm. Treating "kickoff before as_of" as "result available" lets a final score
or the play-by-play of an unfinished game reach a pregame feature. So a completed game's result (its score,
and every aggregate built from its plays) counts as available only once `RESULT_LAG` has passed since its
kickoff. The stored data has no completion timestamp, so the lag is a deliberately conservative bound: an
NFL game normally ends within about 3.5 hours, and a long weather delay or overtime stays under 6.

Two consequences, both exercised by tests:
* Per-target features (Elo, rolling EPA) skip a source game when `kickoff + RESULT_LAG >= as_of`.
* Fold-level training sets (weekly rating fits, walk-forward training rows, live pipeline fits) are cut at
  `training_bound(cutoff)`: the week's first kickoff, minus the longest feature lead (the first game of the
  week has the earliest as_of), minus the lag. Real NFL schedules leave days between a week's first kickoff
  and the previous week's last, so the stored numbers do not move; the bound only matters for a fixture or a
  schedule that really does overlap.

This module imports nothing from the rest of the lab so every layer can use it.
"""
from __future__ import annotations

from datetime import timedelta
from typing import TypeVar

RESULT_LAG = timedelta(hours=6)
FEATURE_LEAD = timedelta(minutes=60)  # the largest as_of lead: as_of = kickoff - 60 minutes (pregame.build)

T = TypeVar("T")


def result_known_at(kickoff: T) -> T:
    """The instant a game's result may be used: its kickoff plus RESULT_LAG (datetime or pandas Timestamp)."""
    return kickoff + RESULT_LAG


def training_bound(cutoff: T) -> T:
    """Training rows must kick off strictly before this: every result is known by the fold's earliest as_of."""
    return cutoff - FEATURE_LEAD - RESULT_LAG
