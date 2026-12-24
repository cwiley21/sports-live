"""ID-04 seed: nflverse ESPN ids for the current and next NFL week as decided nflverse game links.

Runs from a scheduled job (daily plus on NFL week change), gated OFF by default by
settings.id_map_seed_enabled (which gates only this job; public-request writes have their own
switch, id_map_request_writes_enabled). Writes only provider_id_links / events through the linking service;
never Game rows. Flushes only: the caller owns the commit. Matching during an ESPN outage needs no
ESPN call: schedule candidates come from nflverse_games (see src/linking/schedule.py).
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta
from typing import Callable, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.linking.records import ProviderRecord
from src.linking.service import link_record
from src.models import NflverseGame
from src.nflverse.duplicates import duplicate_espn_ids
from src.nflverse.identity import PROVIDER, SPORT, _date, app_first_season
from src.nflverse.teams import UnknownTeamCode, resolve_team

logger = logging.getLogger(__name__)

COUNT_KEYS = ("linked", "quarantined", "unchanged", "conflict", "no_espn", "duplicate_espn",
              "unknown_team", "outside_app_history")
_OUTCOME = {"auto": "linked", "quarantined": "quarantined", "unchanged": "unchanged",
            "conflict": "conflict", "invalidated": "quarantined"}

# (season, season_type, week) last seeded by week_changed_run; None until the first run.
_last_seeded_week: Optional[tuple] = None


def _naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def select_weeks(db: Session, now: datetime) -> list[tuple]:
    """Current (earliest unplayed) and next NFL week as (season, season_type, week) tuples."""
    cutoff = _naive(now) - timedelta(days=1)
    rows = db.execute(
        select(NflverseGame.season, NflverseGame.season_type, NflverseGame.week,
               func.min(NflverseGame.kickoff_utc).label("first"))
        .where(NflverseGame.home_score.is_(None), NflverseGame.week.is_not(None),
               NflverseGame.kickoff_utc.is_not(None), NflverseGame.kickoff_utc >= cutoff)
        .group_by(NflverseGame.season, NflverseGame.season_type, NflverseGame.week)
        .order_by("first").limit(2)).all()
    return [(r[0], r[1], r[2]) for r in rows]


def seed_nfl_weeks(db: Session, now: datetime) -> dict:
    counts = Counter({k: 0 for k in COUNT_KEYS})
    weeks = select_weeks(db, now)
    first = app_first_season(db)
    for season, stype, week in weeks:
        games = db.execute(select(NflverseGame).where(
            NflverseGame.season == season, NflverseGame.season_type == stype,
            NflverseGame.week == week).order_by(NflverseGame.game_id)).scalars().all()
        if not games:
            continue
        dup = duplicate_espn_ids(db, season)
        for g in games:
            if first is None or g.season < first:
                counts["outside_app_history"] += 1
                continue
            if not g.espn:
                counts["no_espn"] += 1
                continue
            try:
                resolve_team(g.home_team)
                resolve_team(g.away_team)
            except UnknownTeamCode:
                counts["unknown_team"] += 1
                continue
            duplicate = g.espn in dup
            day = _date(g.gameday)
            rec = ProviderRecord(
                provider=PROVIDER, sport=SPORT, entity_type="game", provider_key=g.game_id,
                name=f"{g.away_team} @ {g.home_team}", team_abbr=g.home_team,
                crosswalk={} if duplicate else {"espn": g.espn}, as_of_date=day,
                extra={"game_date": day.isoformat() if day else None,
                       "home_team_abbr": g.home_team, "away_team_abbr": g.away_team})
            result = link_record(db, rec, now=_naive(now))
            if duplicate:
                counts["duplicate_espn"] += 1
            else:
                counts[_OUTCOME[result.outcome]] += 1
    out = dict(counts)
    logger.info("id_map seed weeks=%s counts=%s", weeks, out)
    return out


def week_changed_run(db: Session, now: datetime,
                     commit: Optional[Callable[[], None]] = None) -> Optional[dict]:
    """Seed when the current week differs from the last seeded one (first run counts as changed).

    When commit is given it runs before the week is recorded as seeded, so a failed commit
    leaves the week unseeded and the next check retries it."""
    global _last_seeded_week
    weeks = select_weeks(db, now)
    current = weeks[0] if weeks else None
    if current is None or current == _last_seeded_week:
        return None
    result = seed_nfl_weeks(db, now)
    if commit is not None:
        commit()
    _last_seeded_week = current
    return result
