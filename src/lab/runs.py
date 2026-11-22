"""Analyst runs service (plan 15.1-18, LAB-151-01, -02): create, list, read and show spec runs.

Learner notes
-------------
* A run is a `lab_runs` row whose `created_by` is `user:<id>`, whose `spec_json` is a validated ExperimentSpec and
  whose `visibility` is `private` (owner and admins) or `public` (every analyst). Runs the CLI or the scheduler
  create (`created_by` of `cli` or `job`) are not part of this API.
* The visibility rule lives in ONE SQL filter (`visible_runs_query`), never in Python after loading, and `can_view`
  repeats the same rule for a row already in hand. A hidden run and a missing run look the same to the caller.
* The stored metrics may hold the frozen-model envelope under the key `artifact`. It is never sent to a browser:
  `run_view` removes that key at every depth and only reports `artifact_available`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional

from sqlalchemy import func, or_, select, text

from src.config.settings import settings
from src.lab.jobs import enqueue_lab_run
from src.lab.spec import ExperimentSpec
from src.models import LabRun, ModelVersion

VISIBILITIES = ("private", "public")
OPEN_STATES = ("queued", "running")
STATUS_API = {"queued": "queued", "running": "running", "done": "succeeded", "failed": "failed",
              "timeout": "timed_out"}
ACTOR_PREFIX = "user:"
MAX_LIST_LIMIT = 50


class RunLimitError(Exception):
    """The actor already has lab_max_open_runs_per_user queued or running runs."""


@dataclass(frozen=True)
class Viewer:
    actor: str          # user:<id>
    is_admin: bool


def _owned_by_api():
    return LabRun.created_by.like(ACTOR_PREFIX + "%")


def open_run_count(db, actor: str) -> int:
    return int(db.execute(select(func.count()).select_from(LabRun).where(
        LabRun.created_by == actor, LabRun.status.in_(OPEN_STATES))).scalar() or 0)


# pg_advisory_xact_lock(namespace, hashtext(actor)): serializes one actor's count-then-insert (SRV-WR-05). The
# two-key form lives in a separate key space from the single bigint keys used elsewhere (CAP_LOCK_KEY).
RUN_LIMIT_LOCK_NS = 151181
_ACTOR_LOCK_SQL = text("SELECT pg_advisory_xact_lock(:ns, hashtext(:actor))")


def lock_actor(db, namespace: int, actor: str) -> None:
    """Hold a per-actor transaction lock until the caller commits or rolls back (PostgreSQL only)."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(_ACTOR_LOCK_SQL, {"ns": int(namespace), "actor": str(actor)})


def create_run(db, spec: ExperimentSpec, *, actor: str, visibility: str = "private") -> LabRun:
    """Insert the queued run and its job in ONE transaction and commit. Raises ValueError, RunLimitError.

    The open-run count and the insert run under a per-actor lock, so concurrent requests from one analyst cannot all
    pass the limit check (SRV-WR-05)."""
    if visibility not in VISIBILITIES:
        raise ValueError("invalid_visibility")
    lock_actor(db, RUN_LIMIT_LOCK_NS, actor)
    if open_run_count(db, actor) >= int(settings.lab_max_open_runs_per_user):
        db.rollback()
        raise RunLimitError()
    run = LabRun(kind="backtest", model_key=spec.model_key, spec_json=spec.canonical_dict(),
                 spec_hash=spec.spec_hash, status="queued", created_by=actor, visibility=visibility,
                 time_limit_seconds=int(settings.lab_train_timeout_seconds))
    db.add(run)
    db.flush()
    job, _created = enqueue_lab_run(db, int(run.id))
    run.job_id = int(job.id)
    db.commit()
    return run


def visible_runs_query(viewer: Viewer):
    """SELECT of the API runs this viewer may see; the filter is part of the query."""
    q = select(LabRun).where(_owned_by_api())
    if not viewer.is_admin:
        q = q.where(or_(LabRun.created_by == viewer.actor, LabRun.visibility == "public"))
    return q


def can_view(run: Optional[LabRun], viewer: Viewer) -> bool:
    """The same rule as visible_runs_query for a row already loaded."""
    if run is None or not (run.created_by or "").startswith(ACTOR_PREFIX):
        return False
    return bool(viewer.is_admin or run.created_by == viewer.actor or run.visibility == "public")


def frozen_version_ids(db, run_ids: Iterable[int]) -> dict:
    """run id -> id of a model_versions row frozen from it, resolved with one IN query."""
    ids = [int(i) for i in run_ids]
    if not ids:
        return {}
    out: dict = {}
    for rid, vid in db.execute(select(ModelVersion.backtest_run_id, ModelVersion.id).where(
            ModelVersion.backtest_run_id.in_(ids)).order_by(ModelVersion.id)).all():
        out.setdefault(int(rid), int(vid))
    return out


def strip_artifact(value: Any) -> Any:
    """A copy of a JSON value without any `artifact` key at any depth."""
    if isinstance(value, dict):
        return {k: strip_artifact(v) for k, v in value.items() if k != "artifact"}
    if isinstance(value, list):
        return [strip_artifact(v) for v in value]
    return value


def _iso(value) -> Optional[str]:
    return None if value is None else value.isoformat()


def _summary(spec_json: Any) -> dict:
    s = spec_json if isinstance(spec_json, dict) else {}
    return {"sport": s.get("sport"), "target": s.get("target"), "stat": s.get("stat"),
            "variant": s.get("variant"), "model_type": s.get("model_type"),
            "n_features": len(s.get("features") or []), "first_test_season": s.get("first_test_season"),
            "last_season": s.get("last_season")}


def run_view(run: LabRun, viewer: Viewer, *, frozen_version_id: Optional[int] = None,
             include_results: bool = True) -> dict:
    metrics = run.metrics_json if isinstance(run.metrics_json, dict) else {}
    artifact = metrics.get("artifact")
    note = metrics.get("artifact_note")
    if run.created_by == viewer.actor:
        creator: Optional[str] = "you"
    elif viewer.is_admin:
        creator = run.created_by
    else:
        creator = None
    progress = run.progress_json if isinstance(run.progress_json, dict) else None
    view = {
        "id": int(run.id), "status": STATUS_API.get(run.status, "failed"), "visibility": run.visibility,
        "creator": creator, "mine": run.created_by == viewer.actor,
        "summary": _summary(run.spec_json), "spec": run.spec_json if isinstance(run.spec_json, dict) else None,
        "requested_at": _iso(run.created_at), "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at), "progress": progress,
        "time_limit_seconds": run.time_limit_seconds,
        "error": run.error if run.status in ("failed", "timeout") else None,
        "artifact_available": bool(isinstance(artifact, dict) and artifact),
        "artifact_note": note if isinstance(note, str) else None,
        "frozen_version_id": frozen_version_id,
        "results": strip_artifact(metrics) if (include_results and run.status == "done" and metrics) else None,
    }
    return view


def list_runs(db, viewer: Viewer, *, limit: int = 20, offset: int = 0) -> list:
    limit = max(1, min(int(limit), MAX_LIST_LIMIT))
    rows = db.execute(visible_runs_query(viewer).order_by(LabRun.id.desc()).limit(limit)
                      .offset(max(0, int(offset)))).scalars().all()
    frozen = frozen_version_ids(db, [r.id for r in rows])
    return [run_view(r, viewer, frozen_version_id=frozen.get(int(r.id)), include_results=True) for r in rows]


def get_run_view(db, viewer: Viewer, run_id: int) -> Optional[dict]:
    row = db.execute(visible_runs_query(viewer).where(LabRun.id == int(run_id))).scalar_one_or_none()
    if not can_view(row, viewer):
        return None
    return run_view(row, viewer, frozen_version_id=frozen_version_ids(db, [row.id]).get(int(row.id)))
