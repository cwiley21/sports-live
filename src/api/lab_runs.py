"""Analytics Lab runs API (plan 15.1-18, LAB-151-01, -02): create, list and read analyst runs, plus the catalog.

POST /lab/runs        analyst + CSRF header: validate an ExperimentSpec, store it, queue one lab_run job (201)
GET  /lab/runs        analyst: visible runs, newest first (admin: all; analyst: own and public)
GET  /lab/runs/{id}   analyst: one visible run; a hidden run and a missing run return the same 404
GET  /lab/catalog     analyst: the validated catalog for a sport, target and variant (same module as the validator)
                      plus the starter presets

Roles are enforced server-side before any other work, so an anonymous caller gets 401 and a plain user 403 on
every route. Error bodies use fixed codes and never echo caller text. All responses are private to the caller.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from src.api.admin.deps import admin_csrf_header
from src.config.settings import settings
from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.core.roles import has_role, require_role
from src.lab import presets as lab_presets
from src.lab import runs as lab_runs
from src.lab import spec as lab_spec
from src.lab.runs import RunLimitError, Viewer

router = APIRouter(prefix="/lab", tags=["lab-runs"])

ANALYST_READ_DEPENDENCIES = [Depends(require_role("analyst"))]
# role first (anonymous gets 401, a plain user 403), then the CSRF header
ANALYST_WRITE_DEPENDENCIES = [Depends(require_role("analyst")), Depends(admin_csrf_header)]

_PRIVATE_HEADERS = {"Cache-Control": "private", "Vary": "Authorization, Cookie"}
RUN_UNAVAILABLE = "run_unavailable"


class CreateRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: dict
    visibility: str = "private"


def _private(response: Response) -> None:
    for key, value in _PRIVATE_HEADERS.items():
        response.headers[key] = value


def _viewer(request: Request, db: Session) -> Viewer:
    user = resolve_request_user(db, request)
    return Viewer(actor=f"user:{user.id}", is_admin=has_role(db, user, "admin"))


def _error(status: int, body: dict) -> JSONResponse:
    return JSONResponse(status_code=status, content=body, headers=_PRIVATE_HEADERS)


@router.post("/runs", status_code=201, dependencies=ANALYST_WRITE_DEPENDENCIES)
def create_run(body: CreateRunBody, request: Request, response: Response, db: Session = Depends(get_db)):
    if body.visibility not in lab_runs.VISIBILITIES:
        return _error(422, {"error": "invalid_visibility", "code": "invalid_visibility"})
    try:
        spec = lab_spec.validate_spec(body.spec)
    except lab_spec.SpecError as exc:
        return _error(422, {"error": "invalid_spec", "code": exc.code, "field": exc.field})
    viewer = _viewer(request, db)  # the creator comes from the session, never from the body (T-15.1-90)
    if not settings.lab_runner_enabled:  # nothing would ever claim the job (SRV-WR-06)
        return _error(503, {"error": "lab_runner_disabled", "code": "lab_runner_disabled"})
    try:
        run = lab_runs.create_run(db, spec, actor=viewer.actor, visibility=body.visibility)
    except RunLimitError:
        return _error(429, {"error": "too_many_open_runs", "code": "too_many_open_runs"})
    _private(response)
    return lab_runs.run_view(run, viewer)


@router.get("/runs", dependencies=ANALYST_READ_DEPENDENCIES)
def list_runs(request: Request, response: Response, limit: int = Query(20, ge=1, le=lab_runs.MAX_LIST_LIMIT),
              offset: int = Query(0, ge=0, le=100_000), db: Session = Depends(get_db)):
    viewer = _viewer(request, db)
    body = {"runs": lab_runs.list_runs(db, viewer, limit=limit, offset=offset), "limit": limit, "offset": offset}
    _private(response)
    return body


@router.get("/runs/{run_id}", dependencies=ANALYST_READ_DEPENDENCIES)
def get_run(request: Request, response: Response, run_id: int = Path(..., ge=1, le=2_147_483_647),
            db: Session = Depends(get_db)):
    viewer = _viewer(request, db)
    view = lab_runs.get_run_view(db, viewer, run_id)
    if view is None:  # hidden and missing are the same response (T-15.1-85)
        return _error(404, {"error": RUN_UNAVAILABLE, "code": RUN_UNAVAILABLE})
    _private(response)
    return view


def _param_bounds(model_types) -> dict:
    out: dict = {}
    for mt in model_types:
        out[mt] = {name: {"type": "int" if typ is int else "float", "min": lo, "max": hi, "default": default}
                   for name, (typ, lo, hi, default) in lab_spec.PARAM_BOUNDS[mt].items()}
    return out


@router.get("/catalog", dependencies=ANALYST_READ_DEPENDENCIES)
def catalog(response: Response, sport: str = Query(..., max_length=10), target: str = Query(..., max_length=30),
            variant: str = Query(..., max_length=12)):
    err: Optional[lab_spec.SpecError] = None
    if sport not in lab_spec.SPORTS:
        err = lab_spec.SpecError("unknown_sport", "sport")
    elif target not in lab_spec.TARGETS:
        err = lab_spec.SpecError("unknown_target", "target")
    elif variant not in lab_spec.VARIANTS:
        err = lab_spec.SpecError("unknown_variant", "variant")
    else:
        info = lab_spec.TARGETS[target]
        lab_spec.ensure_entity_catalog(info.entity)
        if sport not in info.sports or info.entity not in lab_spec.ENTITY_CATALOGS:
            err = lab_spec.SpecError("target_unavailable", "target")
    if err is not None:
        return _error(422, {"error": "invalid_catalog_query", "code": err.code, "field": err.field})
    model_types = lab_spec.allowed_model_types(target)
    body: dict[str, Any] = {
        "features": lab_spec.catalog_for(sport, target, variant),
        "model_types": list(model_types),
        "params": _param_bounds(model_types),
        "seasons": {"first_test_min": lab_spec.MIN_FIRST_TEST[sport], "max": lab_spec.MAX_SEASON,
                    "max_span": lab_spec.MAX_SPAN},
        "limits": {"max_features": lab_spec.MAX_FEATURES},
        "presets": lab_presets.list_presets(),
    }
    _private(response)
    return body
