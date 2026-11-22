"""Simple baselines: the always-home pick and the expanding home-win rate.

These set the floor. If a model cannot beat "pick the home team every time" on accuracy, or the
long-run home win rate on Brier, it has learned nothing about football.
"""
from __future__ import annotations

from typing import Iterable, Optional


def expanding_home_rate(games_before: Iterable[Optional[bool]]) -> float:
    """Mean home win of the games strictly BEFORE the target; 0.5 when there are none.

    The caller passes only earlier games (the as-of rule, R-07); this function cannot tell, so the
    ordering contract lives with the caller. Entries are home-win flags (True/False/1/0); None
    (an unplayed or unscored game) is skipped.
    """
    wins = total = 0
    for flag in games_before:
        if flag is None:
            continue
        total += 1
        wins += 1 if flag else 0
    return wins / total if total else 0.5


def always_home_pick() -> int:
    """The accuracy baseline: always predict that the home team wins (class 1)."""
    return 1
