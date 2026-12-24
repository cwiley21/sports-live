"""Shared live-status vocabulary and monotonic score guard (display-only, pure).

No imports from src.config, src.data, src.jobs, src.analytics or main, so this module can be
imported anywhere without cycles. It never self-activates; callers gate it on the kill switch.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any, Optional

LIVE_STATES = ("pre", "in", "post")
_MLB_FINAL_STATUS = "STATUS_FINAL"
_SIDES = ("homeTeam", "awayTeam")


def normalise_state(raw: Any) -> str:
    """Allow-list of pre/in/post; anything else (None, odd strings, non-str) is 'unknown'."""
    if isinstance(raw, str) and raw in LIVE_STATES:
        return raw
    return "unknown"


def is_live(state: Any) -> bool:
    """Only 'in' is live; 'unknown' is never live."""
    return state == "in"


def internal_state(sport: str, raw_state: Any, status_name: Optional[str] = None) -> str:
    """State for internal decisions.

    MLB 'post' counts only when status_name (raw ESPN status.type.name, the same field
    resolution.is_mlb_final checks) is STATUS_FINAL; otherwise 'unknown' so it is never final.
    The served body still uses normalise_state (keeps 'post').
    """
    state = normalise_state(raw_state)
    if sport == "mlb" and state == "post":
        return "post" if status_name == _MLB_FINAL_STATUS else "unknown"
    return state


class ScoreGuard:
    """Hold a score at its last served value when a later read is lower (per sport/game/side)."""

    def __init__(self, maxsize: int = 512) -> None:
        self._maxsize = maxsize
        self._last: "OrderedDict[tuple, int]" = OrderedDict()
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._last.clear()

    def __len__(self) -> int:
        return len(self._last)

    def apply(self, sport: str, game_id: Any, game: dict) -> dict:
        if not isinstance(game, dict):
            return game
        with self._lock:
            for side in _SIDES:
                team = game.get(side)
                if not isinstance(team, dict):
                    continue
                score = team.get("score")
                if isinstance(score, bool) or not isinstance(score, int):
                    continue
                key = (sport, game_id, side)
                last = self._last.get(key)
                if last is not None and score < last:
                    team["score"] = last
                    score = last
                self._last[key] = score
                self._last.move_to_end(key)
                while len(self._last) > self._maxsize:
                    self._last.popitem(last=False)
        return game


score_guard = ScoreGuard()
