"""PostgreSQL rejects writer values longer than a VARCHAR(n) column, so clip them first."""
from typing import Optional

COLUMN_LIMITS = {
    "llm_advice_cache.advice": 2000,
    "provider_jobs.last_error": 500,
    "predictions.void_reason": 40,
    "predictions.game_name": 200,
}


def clip(value: Optional[str], limit: int) -> Optional[str]:
    """Keep nullable text within its column's character limit."""
    return None if value is None else value[:limit]
