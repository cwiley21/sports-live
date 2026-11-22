"""NBA season window helpers: pure date functions, no database and no network.

The NBA season runs October through mid-June. The daily refresh is paused in July, August and
September (nothing new to fetch), and the postseason window opens in mid-April (play-in) and runs
through the end of June.

Dates are the US Eastern calendar day, approximated as UTC - 5 hours (the same approximation the
Sportradar and stats.nba.com check handlers use, so no timezone database is needed). A plain
`date` is used as given.

Season labels are ESPN end-year labels: the 2025-26 season is 2026. They come from
`NBAParser.current_espn_year` (September onward belongs to the next label), so there is one
definition of "current season" across the app.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional, Union

from src.ingest.sports.nba import NBAParser

_NBA = NBAParser()
PAUSED_MONTHS = (7, 8, 9)
POSTSEASON_START = (4, 14)  # (month, day), inclusive
POSTSEASON_END = (6, 30)    # inclusive


def _day(value: Union[date, datetime, None]) -> date:
    """The Eastern calendar day for a datetime (UTC assumed), or the date itself."""
    if value is None:
        value = datetime.utcnow()
    if isinstance(value, datetime):
        return (value - timedelta(hours=5)).date()
    return value


def in_season(now: Union[date, datetime, None] = None) -> bool:
    """True from October through June; False in July, August and September."""
    return _day(now).month not in PAUSED_MONTHS


def postseason_active(day: Union[date, datetime, None] = None) -> bool:
    """True from April 14 through June 30 (inclusive)."""
    d = _day(day)
    return POSTSEASON_START <= (d.month, d.day) <= POSTSEASON_END


def current_label(now: Union[date, datetime, None] = None) -> int:
    """The ESPN end-year label of the current season (Nov 2026 -> 2027, Mar 2026 -> 2026)."""
    return _NBA.current_espn_year(_day(now))


def label_bounds(first_season: int, now: Optional[Union[date, datetime]] = None) -> tuple[int, int]:
    """(first, current) labels the backfill accepts."""
    return int(first_season), current_label(now)
