"""Persisted provider health. Written only by jobs, never on a request path.

Functions flush but never commit: the caller (runner, reaper, ingest wrapper) owns the
transaction so health commits atomically with the job transition.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from src.config import settings
from src.core.resilience import redact_secrets
from src.models import ProviderHealth, ProviderHealthEvent

EVENT_RETENTION = timedelta(days=7)


def _now(now: Optional[datetime]) -> datetime:
    return now or datetime.utcnow()


def _row(db: Session, provider: str, job_type: str) -> ProviderHealth:
    # Several workers can finish the first job of a provider simultaneously.
    # An atomic insert avoids a duplicate-key failure; the row lock also keeps
    # their read/modify/write failure counters from losing increments. Refresh
    # an already-loaded ORM identity after waiting for the previous writer.
    db.execute(text(
        "INSERT INTO provider_health (provider, job_type, consecutive_failures) "
        "VALUES (:provider, :job_type, 0) ON CONFLICT (provider, job_type) DO NOTHING"
    ), {"provider": provider, "job_type": job_type})
    return (db.query(ProviderHealth).filter_by(provider=provider, job_type=job_type)
            .populate_existing().with_for_update().one())


def _prune(db: Session, now: datetime) -> None:
    db.query(ProviderHealthEvent).filter(ProviderHealthEvent.at < now - EVENT_RETENTION).delete(
        synchronize_session=False)


def record_success(db: Session, provider: str, job_type: str, now: Optional[datetime] = None) -> None:
    now = _now(now)
    row = _row(db, provider, job_type)
    row.last_success_at = now
    row.consecutive_failures = 0
    row.updated_at = now
    db.add(ProviderHealthEvent(provider=provider, job_type=job_type, outcome="success", at=now))
    _prune(db, now)
    db.flush()


def record_failure(db: Session, provider: str, job_type: str, error, now: Optional[datetime] = None) -> None:
    now = _now(now)
    # Both health tables enforce their VARCHAR limits on PostgreSQL. Redact
    # before slicing so a clipped secret cannot escape pattern matching.
    limit = max(0, min(int(settings.provider_error_max_chars),
                       ProviderHealth.last_error.property.columns[0].type.length,
                       ProviderHealthEvent.error.property.columns[0].type.length))
    text = redact_secrets(str(error))[:limit]
    row = _row(db, provider, job_type)
    row.last_failure_at = now
    row.consecutive_failures = (row.consecutive_failures or 0) + 1
    row.last_error = text
    row.updated_at = now
    db.add(ProviderHealthEvent(provider=provider, job_type=job_type, outcome="failure", error=text, at=now))
    _prune(db, now)
    db.flush()


def last_success(db: Session, provider: str, job_type: str) -> Optional[datetime]:
    row = db.get(ProviderHealth, (provider, job_type))
    return row.last_success_at if row is not None else None


def consecutive_failures(db: Session, provider: str, job_type: str) -> int:
    row = db.get(ProviderHealth, (provider, job_type))
    return int(row.consecutive_failures or 0) if row is not None else 0


def provider_summary(db: Session, provider: str, now: Optional[datetime] = None) -> dict:
    now = _now(now)
    last_ok = db.query(func.max(ProviderHealth.last_success_at)).filter(
        ProviderHealth.provider == provider).scalar()
    failures = db.query(func.count(ProviderHealthEvent.id)).filter(
        ProviderHealthEvent.provider == provider, ProviderHealthEvent.outcome == "failure",
        ProviderHealthEvent.at >= now - timedelta(hours=24)).scalar() or 0
    latest = (db.query(ProviderHealthEvent.error)
              .filter(ProviderHealthEvent.provider == provider, ProviderHealthEvent.outcome == "failure")
              .order_by(ProviderHealthEvent.at.desc(), ProviderHealthEvent.id.desc()).first())
    return {"last_success_at": last_ok, "failures_24h": int(failures),
            "last_error": latest[0] if latest else None}
