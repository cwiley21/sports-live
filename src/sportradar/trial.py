"""Trial clock and purge status for the Sportradar provider row (pure date arithmetic)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.config import settings
from src.models import AnalyticsValue
from src.sportradar.preview import utc_iso
from src.sportradar.purge import PURGE_COMMAND, SOURCE_KEY

PURGE_GRACE_DAYS = 30
_WARN_DAYS = 7


def purge_state(trial_ends_on: Optional[date], stored_count: int, today: date) -> dict:
    """Precedence: nothing stored -> none; no end date -> not_set; else by days to purge."""
    due = trial_ends_on + timedelta(days=PURGE_GRACE_DAYS) if trial_ends_on else None
    days = (due - today).days if due else None
    if not stored_count:
        state = "none"
    elif due is None:
        state = "not_set"
    elif days < 0:
        state = "overdue"
    elif days <= _WARN_DAYS:
        state = "warn"
    else:
        state = "neutral"
    return {"state": state, "purge_due_on": due, "days_to_purge": days}


def _iso(value) -> Optional[str]:
    return value.isoformat() if value is not None else None


def trial_summary(db: Session, today: Optional[date] = None) -> dict:
    today = today or datetime.utcnow().date()
    ends = settings.sportradar_trial_ends_on
    count, oldest = db.execute(
        select(func.count(), func.min(AnalyticsValue.fetched_at))
        .where(AnalyticsValue.source_key == SOURCE_KEY)).one()
    count = int(count or 0)
    info = purge_state(ends, count, today)
    if isinstance(oldest, str):
        oldest = datetime.fromisoformat(oldest)
    return {
        # Date-only values: the client must show them without a time zone shift.
        "trial_ends_on": _iso(ends), "purge_due_on": _iso(info["purge_due_on"]),
        "purge_state": info["state"], "days_to_purge": info["days_to_purge"],
        "stored_count": count, "oldest_fetched_at": utc_iso(oldest),
        "purge_command": PURGE_COMMAND,
    }
