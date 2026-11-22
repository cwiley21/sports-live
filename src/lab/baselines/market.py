"""Market baseline: the closing-line probability with the sportsbook margin removed.

This is a BENCHMARK, never a model feature (D-09): the closing line is only known at kickoff, so
using it as an input would leak information a pre-game forecast does not have.

Learner note (vig). A sportsbook's two implied probabilities add up to MORE than 1; the extra is the
vig (the book's margin). Dividing each side by the sum removes the margin and leaves a fair-looking
probability:  p_home = implied(home) / (implied(home) + implied(away)).

Pure functions, no I/O, no scikit-learn. The values are deliberately NOT rounded: rounding the
implied probabilities to four decimals would shift Brier skill versus the market by a visible
amount, so the production helper in src/data/odds.py (which rounds for display) is not used here.
"""
from __future__ import annotations

import math
from typing import Any, Optional


def _as_float(value: Any) -> Optional[float]:
    """float(value), or None for None, non-numbers, booleans, NaN and infinity."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def implied(american: Any) -> Optional[float]:
    """Implied probability (vig included) from American odds, or None when invalid.

    +250 -> 100/350, -110 -> 110/210. Valid American odds are <= -100 or >= +100; anything in
    between (including 0) is not a real price, so it returns None instead of a made-up number.
    """
    a = _as_float(american)
    if a is None:
        return None
    if a >= 100:
        return 100.0 / (a + 100.0)
    if a <= -100:
        return -a / (-a + 100.0)
    return None


def no_vig_home(home_ml: Any, away_ml: Any) -> Optional[float]:
    """Proportional vig removal; None when either side is missing or invalid."""
    ih = implied(home_ml)
    ia = implied(away_ml)
    if ih is None or ia is None:
        return None
    return ih / (ih + ia)


def _get(game: Any, name: str) -> Any:
    """Read a field from an ORM row, a SimpleNamespace or a dict."""
    if isinstance(game, dict):
        return game.get(name)
    return getattr(game, name, None)


def market_prob_from_row(game: Any) -> Optional[float]:
    """No-vig home win probability from an NflverseGame-like row's closing moneylines."""
    return no_vig_home(_get(game, "home_moneyline"), _get(game, "away_moneyline"))


def market_margin_from_row(game: Any) -> Optional[float]:
    """Expected home margin of victory implied by the market.

    `home_spread` is the home-side handicap (negative when home is favored), so the expected home
    margin is its negative: home_spread -3.5 means the market expects home to win by 3.5.
    """
    spread = _as_float(_get(game, "home_spread"))
    return None if spread is None else -spread
