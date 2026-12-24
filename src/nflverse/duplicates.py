"""Shared duplicate-ESPN rule (Phase 31 WR-05, owner decision 2026-12-11).

An ESPN id that appears on more than one nflverse game in a season is quarantined, never linked.
The seed job, the nflverse identity job and the fallback schedule matcher all use this one helper,
so their link states agree and rows stop flipping between runs.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.models import NflverseGame


def duplicate_espn_ids(db: Session, season) -> set:
    """ESPN ids shared by two or more nflverse games in the given season."""
    return {
        e for e, n in db.execute(
            select(NflverseGame.espn, func.count()).where(
                NflverseGame.season == season, NflverseGame.espn.is_not(None)
            ).group_by(NflverseGame.espn)
        ).all() if n > 1
    }
