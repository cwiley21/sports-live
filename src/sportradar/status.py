"""Read-only provider status helpers for the preview route (admin notes only)."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.config import settings
from src.models import ProviderHealth, ProviderIdLink
from src.providers.sportradar.http import AUTH_REJECTED_PREFIX

PROVIDER = "sportradar"
_LINKED = ("auto", "confirmed", "created")


def auth_rejected(db: Session) -> bool:
    """True while the newest failure is an auth rejection that no later success has cleared."""
    rows = db.execute(select(ProviderHealth).where(ProviderHealth.provider == PROVIDER)).scalars().all()
    for row in rows:
        if row.last_failure_at is None or AUTH_REJECTED_PREFIX not in (row.last_error or ""):
            continue
        if row.last_success_at is None or row.last_failure_at > row.last_success_at:
            return True
    return False


def unlinked_player_count(db: Session) -> int:
    stmt = select(func.count()).select_from(ProviderIdLink).where(
        ProviderIdLink.provider == PROVIDER, ProviderIdLink.sport == "nba",
        ProviderIdLink.entity_type == "player", ProviderIdLink.status.not_in(_LINKED))
    return int(db.execute(stmt).scalar_one())


def provider_enabled() -> bool:
    return bool(settings.sportradar_enabled)
