"""Point-in-time player-prop line readers over `player_prop_history` and `lab_prop_windows` (15.1-17).

BENCHMARK-ONLY RULE (D-09 applied to props): the closing capture (the window of the smallest
configured mark, 10 minutes before tip-off by default) exists to grade models against the market.
`line_asof` is the only reader a feature may use; it never returns a row at or after `as_of` and
never returns a row captured in the closing window. `closing_line` is for comparisons only.

A history row is tied to its window by joining `fetched_at` (naive UTC) to the ledger's
`captured_at` (timestamptz); the capture job stamps both with the same instant.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text

from src.config import settings
from src.lab.snapshots import parse_marks, prop_closing_label


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _naive(value: datetime) -> datetime:
    return _aware(value).replace(tzinfo=None)


def _closing_label() -> Optional[str]:
    return prop_closing_label(parse_marks(settings.lab_prop_snapshot_marks_minutes))


def _row(r) -> dict:
    return {"line": r.line, "price": r.price, "fetched_at": _aware(r.fetched_at),
            "label": r.label}


_ASOF_SQL = text("""
    SELECT h.line, h.price, h.fetched_at,
           (SELECT w.label FROM lab_prop_windows w
             WHERE w.sport = h.sport AND w.game_id = h.game_id
               AND w.captured_at = (h.fetched_at AT TIME ZONE 'UTC')
             ORDER BY w.captured_at LIMIT 1) AS label
    FROM player_prop_history h
    WHERE h.sport = :sport AND h.game_id = :game_id AND h.player_id = :player_id
      AND h.stat_type = :stat_type AND h.fetched_at < :as_of
      AND NOT EXISTS (SELECT 1 FROM lab_prop_windows w
                       WHERE w.sport = h.sport AND w.game_id = h.game_id
                         AND w.label = :closing
                         AND w.captured_at = (h.fetched_at AT TIME ZONE 'UTC'))
    ORDER BY h.fetched_at DESC, h.id DESC
    LIMIT 1
""")

_CLOSING_SQL = text("""
    SELECT h.line, h.price, h.fetched_at, :closing AS label
    FROM player_prop_history h
    JOIN lab_prop_windows c
      ON c.sport = h.sport AND c.game_id = h.game_id AND c.label = :closing
    WHERE h.sport = :sport AND h.game_id = :game_id AND h.player_id = :player_id
      AND h.stat_type = :stat_type
      AND (h.fetched_at AT TIME ZONE 'UTC') <= c.captured_at
    ORDER BY h.fetched_at DESC, h.id DESC
    LIMIT 1
""")


def line_asof(db, sport: str, game_id: str, player_id: str, stat_type: str,
              as_of: datetime) -> Optional[dict]:
    """Newest feature-safe line strictly before `as_of`; never the closing capture."""
    r = db.execute(_ASOF_SQL, {
        "sport": sport, "game_id": game_id, "player_id": player_id, "stat_type": stat_type,
        "as_of": _naive(as_of), "closing": _closing_label() or "",
    }).first()
    return _row(r) if r is not None else None


def closing_line(db, sport: str, game_id: str, player_id: str, stat_type: str) -> Optional[dict]:
    """The line standing at the closing capture, for grading comparisons only (never a feature).

    An unchanged line writes no history row at the closing instant, so this returns the latest row
    at or before the closing ledger time. None when the game has no closing capture.
    """
    label = _closing_label()
    if not label:
        return None
    r = db.execute(_CLOSING_SQL, {
        "sport": sport, "game_id": game_id, "player_id": player_id, "stat_type": stat_type,
        "closing": label,
    }).first()
    return _row(r) if r is not None else None
