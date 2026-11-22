"""Pure decision logic for resolving straight-pick predictions.

No database, network, or implicit clock access: every "now" is a parameter.
A push (exact tie against a line) counts as a loss, never a refund.
"""
from datetime import datetime, timedelta
from typing import Optional


def _covers(margin: float) -> bool:
    """A bet wins only on a strictly positive margin (zero = push = loss)."""
    return margin > 0


def determine_outcome(
    prediction_type: str,
    pick: str,
    home_abbr: str,
    away_abbr: str,
    home_score: int,
    away_score: int,
    spread: Optional[float] = None,
    total: Optional[float] = None,
) -> bool:
    """Return True for a win, False for a loss (pushes and bad input fail closed)."""
    pick_u = (pick or "").upper()
    home_u = (home_abbr or "").upper()
    away_u = (away_abbr or "").upper()

    if prediction_type == "moneyline":
        if pick_u == home_u:
            return _covers(home_score - away_score)
        if pick_u == away_u:
            return _covers(away_score - home_score)
        return False

    if prediction_type == "spread":
        if spread is None:
            return False
        # spread is the HOME line (negative = home favored)
        if pick_u == home_u:
            return _covers(home_score - away_score + spread)
        if pick_u == away_u:
            return _covers(away_score - home_score - spread)
        return False

    if prediction_type == "over_under":
        if total is None:
            return False
        combined = home_score + away_score
        if pick_u == "OVER":
            return _covers(combined - total)
        if pick_u == "UNDER":
            return _covers(total - combined)
        return False

    return False


def is_ready_to_resolve(
    status_state: Optional[str],
    game_start_time: datetime,
    now: datetime,
    settle_buffer: timedelta = timedelta(hours=4),
) -> bool:
    """True once the game is final and the settle buffer after kickoff has elapsed."""
    return status_state == "post" and (now - game_start_time) >= settle_buffer


def is_void(
    status_state: Optional[str],
    game_start_time: datetime,
    now: datetime,
    void_after: timedelta = timedelta(hours=24),
) -> bool:
    """True when a game never went final within the generous void window."""
    return status_state != "post" and (now - game_start_time) >= void_after


# --- MLB rules (pure; statuses documented in tests/fixtures/mlb/README.md item (j)) ---

MLB_FINAL_STATUSES = frozenset({"STATUS_FINAL"})


def is_tied_moneyline(prediction_type: str, home_score: int, away_score: int) -> bool:
    """A tied MLB moneyline is void (refund), not a loss."""
    return prediction_type == "moneyline" and home_score == away_score


def is_mlb_final(status_name: Optional[str]) -> bool:
    """MLB picks settle only on STATUS_FINAL; state == 'post' alone is not enough."""
    return status_name in MLB_FINAL_STATUSES


def is_suspension_void(
    status_name: Optional[str],
    was_suspended: bool,
    state: Optional[str],
    scheduled_start: datetime,
    current_start: Optional[datetime],
    now: datetime,
    window: timedelta,
) -> bool:
    """True when the pick must NOT be settled on a score (left open or void).

    `state` is accepted for signature stability and never makes a non-final game settle.
    """
    elapsed = now - scheduled_start
    final = is_mlb_final(status_name)
    name_u = (status_name or "").upper()

    if not final and (
        was_suspended or any(tok in name_u for tok in ("POSTPON", "SUSPEND", "CANCEL"))
    ):
        return True
    if final and was_suspended and elapsed >= window:
        return True
    if (
        current_start is not None
        and (current_start - scheduled_start) >= window
        and elapsed >= window
    ):
        return True
    return False
