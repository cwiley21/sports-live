"""Analytics Lab admin API: frozen versions, the publish gate and the live-writer health block (plan 15-10).

GET  /lab/model-versions                       analyst: versions, live track record, gate, live_writer block
POST /lab/models/{model_key}/freeze            admin + CSRF header: freeze the current recipe as the next version
POST /lab/runs/{run_id}/freeze                 admin + CSRF header: freeze one exact done analyst run (with its artifact)
POST /lab/model-versions/{version_id}/publish  admin + CSRF header: publish when the gate passes (409 otherwise)
POST /lab/model-versions/{version_id}/retire   admin + CSRF header: retire the active publication

Roles are enforced server-side on every route (D-23): the role check runs first, so an anonymous caller gets 401
and a signed-in user without the role gets 403. The admin actor recorded in created_by, published_by and
retired_by is `user:<id>` of the authenticated admin. DB-only: no provider call and no fitting happen here.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from src.api.admin import deps as admin_deps
from src.config.settings import settings
from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.core.roles import require_role
from src.lab import live, live_values, publish as publishing, versions
from src.lab.defaults import DEFAULT_MODELS
from src.lab.ratings import store
from src.models import LabRun, ModelPublication, ModelVersion

router = APIRouter(prefix="/lab", tags=["lab"])

HORIZON_DAYS = 8  # same horizon the weekly rating refresh uses (store.UPCOMING_DAYS)

# Upcoming ESPN games (state 'pre') matched to nflverse whose (season, week) has no stored ridge fit: exactly the
# condition that makes the live writer skip a game (skipped_no_fit). Stored data only: no fitting happens here.
_MISSING_FIT_SQL = text(
    "SELECT ng.season AS season, ng.week AS week, count(*) AS n_games, min(ng.kickoff_utc) AS first_kickoff "
    "FROM nflverse_games ng JOIN games g ON g.espn_id = ng.espn AND g.sport = 'nfl' "
    "WHERE g.state = 'pre' AND ng.week IS NOT NULL AND ng.season_type IN ('REG', 'POST') "
    "AND ng.kickoff_utc > :now AND ng.kickoff_utc <= :horizon "
    "AND NOT EXISTS (SELECT 1 FROM rating_fits rf WHERE rf.sport = :sport AND rf.kind = :kind "
    "AND rf.season = ng.season AND rf.week = ng.week) "
    "GROUP BY ng.season, ng.week ORDER BY ng.season, ng.week")


def _iso(value):
    return None if value is None else value.isoformat()


def _actor(request: Request, db: Session) -> str:
    return f"user:{resolve_request_user(db, request).id}"


def live_writer_block(db: Session, now: datetime) -> dict:
    """How many upcoming games the writer would skip for want of a stored rating fit (decision 6 = A)."""
    block = {"horizon_days": HORIZON_DAYS, "games_without_fit": 0, "missing_fit_weeks": []}
    if db.execute(text("SELECT 1 FROM model_versions LIMIT 1")).first() is None:
        return block
    rows = db.execute(_MISSING_FIT_SQL, {"now": now, "horizon": now + timedelta(days=HORIZON_DAYS),
                                         "sport": store.SPORT, "kind": store.KIND}).fetchall()
    block["missing_fit_weeks"] = [{"season": int(r.season), "week": int(r.week), "n_games": int(r.n_games),
                                   "first_kickoff_utc": _iso(r.first_kickoff)} for r in rows]
    block["games_without_fit"] = sum(int(r.n_games) for r in rows)
    return block


def _without_brier(value):
    """A copy with every key containing 'brier' removed at any depth (typed targets are never probability-scored)."""
    if isinstance(value, dict):
        return {k: _without_brier(v) for k, v in value.items() if "brier" not in str(k).lower()}
    if isinstance(value, list):
        return [_without_brier(v) for v in value]
    return value


def _version_view(db: Session, v: ModelVersion, now: datetime) -> dict:
    typed = v.target != "home_win"
    # A typed version (margin, total, player stat) shows an evidence-only error record, never a Brier score; its
    # publish gate refuses it (plan 15.1-21), so the gate is shown without the probability figures (plan 15.1-24).
    track = live.track_record(db, v.id)
    pub = publishing.active_publication(db, v.id)
    gate = publishing.evaluate_gate(db, v.id, now, track=track)
    view = {
        "id": int(v.id), "model_key": v.model_key, "display_name": versions.display_name(v.model_key, v.spec_json),
        "variant": v.variant, "version": int(v.version), "created_at": _iso(v.created_at),
        "created_by": v.created_by, "spec_hash": v.spec_hash, "backtest_run_id": v.backtest_run_id,
        "published": None if pub is None else {"publication_id": int(pub.id), "published_at": _iso(pub.published_at),
                                               "published_by": pub.published_by, "mode": pub.mode,
                                               "record_mode": publishing.record_mode(pub, track)},
        "track": None if typed else track,
        "gate": _without_brier(gate) if typed else gate,
    }
    if typed:
        view["value_track"] = live_values.value_track_record(db, v.id)
    return view


def registry_block(db: Session) -> list:
    """One entry per registry model: newest frozen version number and newest done backtest of the current recipe."""
    latest = dict(db.execute(select(ModelVersion.model_key, func.max(ModelVersion.version))
                             .group_by(ModelVersion.model_key)).all())
    runs: dict = {}
    for r in db.execute(select(LabRun.id, LabRun.model_key, LabRun.spec_hash, LabRun.metrics_json).where(
            LabRun.kind == "backtest", LabRun.status == "done").order_by(LabRun.id.desc())).all():
        runs.setdefault((r.model_key, r.spec_hash), r)
    out = []
    for key, m in DEFAULT_MODELS.items():
        run = runs.get((key, m.spec_hash))
        n = (run.metrics_json or {}).get("n_predictions") if run is not None else None
        out.append({
            "model_key": key, "display_name": versions.display_name(key), "sport": m.sport,
            "variant": m.variant, "live_only": bool(m.live_only),
            "latest_version": int(latest[key]) if latest.get(key) is not None else None,
            "backtest": None if run is None else {"run_id": int(run.id),
                                                   "n_predictions": int(n) if isinstance(n, (int, float)) else None},
        })
    return out


@router.get("/model-versions", dependencies=[Depends(require_role("analyst"))])
def list_model_versions(response: Response, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    rows = db.execute(select(ModelVersion).order_by(ModelVersion.model_key, ModelVersion.version.desc())
                      ).scalars().all()
    body = {
        "versions": [_version_view(db, v, now) for v in rows],
        "gate_settings": {"min_predictions": int(settings.lab_publish_min_predictions),
                          "require_ci": bool(settings.lab_publish_require_ci)},
        "live_writer": live_writer_block(db, now),
        "registry": registry_block(db),
    }
    response.headers["Cache-Control"] = "private"
    response.headers["Vary"] = "Authorization, Cookie"
    return body


@router.post("/models/{model_key}/freeze", dependencies=admin_deps.ADMIN_DEPENDENCIES)
def freeze_model(request: Request, response: Response,
                 model_key: str = Path(..., pattern=r"^[a-z0-9_]{1,60}$"), db: Session = Depends(get_db)):
    if model_key not in DEFAULT_MODELS:
        raise HTTPException(status_code=404, detail="unknown_model")
    try:
        row = versions.freeze_version(db, model_key, actor=_actor(request, db))
    except versions.FreezeConflict:
        raise HTTPException(status_code=409, detail="freeze_conflict")
    response.headers["Cache-Control"] = "no-store"
    return {"id": int(row.id), "model_key": row.model_key, "version": int(row.version),
            "spec_hash": row.spec_hash, "created_by": row.created_by, "backtest_run_id": row.backtest_run_id}


@router.post("/runs/{run_id}/freeze", dependencies=admin_deps.ADMIN_DEPENDENCIES)
def freeze_run(request: Request, response: Response, run_id: int = Path(..., ge=1, le=2_147_483_647),
               db: Session = Depends(get_db)):
    actor = _actor(request, db)
    try:
        row = versions.freeze_run(db, run_id, actor=actor)
    except versions.RunNotFound:
        raise HTTPException(status_code=404, detail="run_unavailable")
    except versions.FreezeError as exc:
        raise HTTPException(status_code=409, detail=exc.code)
    except versions.FreezeConflict:
        raise HTTPException(status_code=409, detail="freeze_conflict")
    response.headers["Cache-Control"] = "no-store"
    return {"id": int(row.id), "model_key": row.model_key, "version": int(row.version),
            "spec_hash": row.spec_hash, "created_by": row.created_by, "backtest_run_id": row.backtest_run_id}


@router.post("/model-versions/{version_id}/publish", dependencies=admin_deps.ADMIN_DEPENDENCIES)
def publish_version(request: Request, response: Response, version_id: int = Path(..., ge=1, le=2_147_483_647),
                    db: Session = Depends(get_db)):
    actor = _actor(request, db)
    try:
        row = publishing.publish(db, version_id, actor=actor)
    except LookupError:
        raise HTTPException(status_code=404, detail="unknown_version")
    except publishing.AlreadyPublished:
        raise HTTPException(status_code=409, detail={"error": "already_published"})
    except publishing.GateNotMet as exc:
        raise HTTPException(status_code=409, detail={"error": "gate_not_met", "gate": exc.gate})
    response.headers["Cache-Control"] = "no-store"
    return {"publication_id": int(row.id), "model_version_id": int(row.model_version_id),
            "published_by": row.published_by, "published_at": _iso(row.published_at), "mode": row.mode,
            "gate": row.gate_json}


@router.post("/model-versions/{version_id}/retire", dependencies=admin_deps.ADMIN_DEPENDENCIES)
def retire_version(request: Request, response: Response, version_id: int = Path(..., ge=1, le=2_147_483_647),
                   db: Session = Depends(get_db)):
    actor = _actor(request, db)
    try:
        row: ModelPublication = publishing.retire(db, version_id, actor=actor)
    except LookupError:
        raise HTTPException(status_code=404, detail="unknown_version")
    except publishing.NotPublished:
        raise HTTPException(status_code=409, detail={"error": "not_published"})
    response.headers["Cache-Control"] = "no-store"
    return {"publication_id": int(row.id), "model_version_id": int(row.model_version_id),
            "retired_by": row.retired_by, "retired_at": _iso(row.retired_at),
            "retire_reason": row.retire_reason}
