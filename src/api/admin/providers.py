"""Provider health table and job retry (D-10). DB-only reads: no provider call, no budget probe."""
import json
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import case
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.core.resilience import redact_secrets
from src.jobs import budget, health, runner
from src.jobs import registry as job_registry
from src.models import ProviderJob
from src.providers import registry as provider_registry
from src.sportradar import status as sportradar_status, trial as sportradar_trial

logger = logging.getLogger(__name__)
router = APIRouter()

JOB_LIMIT = 100
_STORED = ("failed", "queued", "running")


def _clip(text: Optional[str], limit: int) -> Optional[str]:
    if not text:
        return None
    text = redact_secrets(str(text))
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _canonical(key: Optional[str]) -> str:
    if key is None:
        return ""
    try:
        return provider_registry.canonical_key(key)
    except KeyError:
        return key


def _label(key: Optional[str]) -> str:
    if not key:
        return ""
    try:
        return provider_registry.get_provider(key).label
    except KeyError:
        return key


def _cursor_label(job: ProviderJob) -> Optional[str]:
    if not job.cursor_json:
        return None
    try:
        cursor = json.loads(job.cursor_json)
    except ValueError:
        return _clip(job.cursor_json, 80)
    if not cursor:
        return None
    handler = job_registry.get_handler(job.provider, job.job_type)
    fn = getattr(handler, "cursor_label", None)
    if callable(fn):
        try:
            return _clip(str(fn(cursor)), 80)
        except Exception:
            logger.warning("cursor_label failed for job %s", job.id)
    return _clip(json.dumps(cursor, separators=(",", ":"), sort_keys=True), 80)


def _order(specs: list) -> list:
    return sorted(specs, key=lambda s: (s.key != "espn", s.key))


def _job_shape(job: ProviderJob) -> dict:
    return {
        "id": job.id, "provider": job.provider or "", "provider_label": _label(job.provider),
        "job_type": job.job_type, "partition_label": job.partition_key or "",
        "status": runner.display_status(job), "attempts": job.attempts or 0,
        "max_attempts": job.max_attempts or 0, "cursor_label": _cursor_label(job),
        "last_error": _clip(job.last_error, 200), "can_retry": job.status == "failed",
    }


@router.get("/providers")
def get_providers(db: Session = Depends(get_db)):
    jobs = (db.query(ProviderJob).filter(ProviderJob.status.in_(_STORED))
            .order_by(case((ProviderJob.status == "failed", 0), else_=1), ProviderJob.id)
            .limit(JOB_LIMIT).all())
    failed = {}
    for key, in db.query(ProviderJob.provider).filter(ProviderJob.status == "failed").all():
        failed[_canonical(key)] = failed.get(_canonical(key), 0) + 1
    rows = []
    for spec in _order(provider_registry.all_providers()):
        state = provider_registry.provider_state(spec)
        summary = health.provider_summary(db, spec.key)
        status = budget.budget_status(db, spec.key)
        rows.append({
            "provider": spec.key, "provider_label": spec.label,
            "enabled": state.enabled, "configured": state.configured,
            "last_success_at": summary["last_success_at"], "failures_24h": summary["failures_24h"],
            "last_error": _clip(summary["last_error"], 200),
            "budget": status.to_dict() if status is not None else None,
            "jobs_needing_attention": failed.get(spec.key, 0),
            "access_class": spec.access_class,
        })
        if spec.key == "sportradar":
            rows[-1]["auth_rejected"] = sportradar_status.auth_rejected(db)
            rows[-1]["trial"] = sportradar_trial.trial_summary(db)
    return {"generated_at": datetime.utcnow(), "providers": rows,
            "jobs": [_job_shape(j) for j in jobs]}


@router.post("/jobs/{job_id}/retry")
def retry(job_id: int, request: Request, db: Session = Depends(get_db)):
    actor = resolve_request_user(db, request)
    try:
        job = runner.retry_job(db, job_id)
    except runner.JobNotFound:
        raise HTTPException(status_code=404, detail="not_found")
    except runner.JobAlreadyQueued:
        raise HTTPException(status_code=409, detail="already_queued")
    logger.info("admin %s retried provider job %s", actor.id, job_id)
    return {"id": job.id, "status": job.status}
