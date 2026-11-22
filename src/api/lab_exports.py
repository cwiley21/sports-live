"""Analytics Lab exports API (plan 15.1-22, LAB-151-06): CSV and Parquet data pulls.

POST /lab/exports                 analyst + CSRF header: a small export streams as text/csv or a Parquet file (200); a larger one is
                                  queued as a lab_export job (202)
GET  /lab/exports/datasets        analyst: dataset ids, labels, column names and kinds, filter specs and formats (form source)
GET  /lab/exports                 analyst: the viewer's exports, newest first (admin: all)
GET  /lab/exports/{id}            analyst: one export; someone else's export and a missing one return the same 404
GET  /lab/exports/{id}/download   analyst: the finished file; 410 export_expired after its 24 hour life

Roles are enforced server-side first (anonymous 401, plain user 403). Error bodies use fixed codes and never echo
caller text. Every response is private to the caller.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from src.api.lab_runs import ANALYST_READ_DEPENDENCIES, ANALYST_WRITE_DEPENDENCIES
from src.config.settings import settings
from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.lab import exports as lab_exports
from src.lab.export_datasets import DATASETS, PROVENANCE_COLUMNS, ExportError
from src.lab.export_writers import WRITERS, available_formats
from src.models import LabExport

router = APIRouter(prefix="/lab/exports", tags=["lab-exports"])

_PRIVATE_HEADERS = {"Cache-Control": "private", "Vary": "Authorization, Cookie"}
_DOWNLOAD_HEADERS = {"Cache-Control": "private, no-store", "Vary": "Authorization, Cookie"}
MAX_LIST_LIMIT = 50


class CreateExportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset: str = Field(..., max_length=40)
    format: str = Field("csv", max_length=10)
    filters: dict = Field(default_factory=dict)


def _delete_staged(path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _error(status: int, body: dict) -> JSONResponse:
    return JSONResponse(status_code=status, content=body, headers=_PRIVATE_HEADERS)


def _coded(status: int, code: str, *, detail: bool = False) -> JSONResponse:
    """The app's {"error", "code"} envelope with one fixed code. `detail` repeats it for older clients."""
    body = {"error": code, "code": code}
    if detail:
        body["detail"] = code
    return _error(status, body)


def _unavailable() -> JSONResponse:
    """The one body for a missing export and an export the caller may not see (T-15.1-108)."""
    return _coded(404, lab_exports.EXPORT_UNAVAILABLE, detail=True)


def _export_error_response(exc: ExportError) -> JSONResponse:
    if exc.code == lab_exports.EXPORT_UNAVAILABLE:
        return _unavailable()
    if exc.code == "not_entitled":
        return _coded(403, "forbidden", detail=True)
    body = {"error": "invalid_export", "code": exc.code, "field": exc.field}
    if exc.code == "format_unavailable":
        body["formats"] = available_formats()
    return _error(422, body)


@router.post("", dependencies=ANALYST_WRITE_DEPENDENCIES)
def create_export(body: CreateExportBody, request: Request, db: Session = Depends(get_db)):
    user = resolve_request_user(db, request)
    try:
        plan = lab_exports.plan_export(db, user, body.dataset, body.format, body.filters)
    except ExportError as exc:
        db.rollback()
        return _export_error_response(exc)
    inline = None
    if plan.mode == "inline":
        try:
            inline = lab_exports.run_inline_export(db, user, plan)
        except lab_exports.InlineOverflow:  # rows arrived since the probe: queue it rather than truncate it
            db.rollback()
            plan = dataclasses.replace(plan, mode="queued")
    if inline is not None:
        export, chunks = inline
        filename = lab_exports.export_filename(plan.dataset.id, export.id, plan.fmt)
        db.close()  # nothing touches the database while the bytes go out
        headers = {**_DOWNLOAD_HEADERS, "Content-Disposition": f'attachment; filename="{filename}"'}
        writer_cls = WRITERS[plan.fmt]
        if isinstance(chunks, list):
            return StreamingResponse(iter(chunks), media_type=writer_cls.content_type, headers=headers)
        # a staged file (Parquet): sent, then deleted once the response is done
        return FileResponse(chunks, media_type=writer_cls.content_type, headers=headers,
                            background=BackgroundTask(_delete_staged, chunks))
    if not settings.lab_runner_enabled:  # a queued export would never be claimed (SRV-WR-06)
        db.rollback()
        return _coded(503, "lab_runner_disabled")
    try:
        export = lab_exports.enqueue_queued_export(db, user, plan)
    except lab_exports.TooManyOpenExports:
        return _coded(429, "too_many_open_exports")
    return JSONResponse(status_code=202, content=lab_exports.export_view(export), headers=_PRIVATE_HEADERS)


def _viewer(request: Request, db: Session):
    user = resolve_request_user(db, request)
    return user, lab_exports.viewer_for(db, user)


def _filter_view(spec) -> dict:
    out: dict = {"name": spec.name, "kind": spec.kind}
    if spec.kind == "choice":
        out["choices"] = list(spec.choices)
    if spec.kind == "int":
        out["min"], out["max"] = spec.lo, spec.hi
    if spec.kind == "str" and spec.pattern:
        out["pattern_hint"] = spec.pattern
    return out


@router.get("/datasets", dependencies=ANALYST_READ_DEPENDENCIES)
def list_datasets(response: Response):
    """The form definition, built only from DATASETS and WRITERS: ids, labels, column names and kinds, filters, formats."""
    for key, value in _PRIVATE_HEADERS.items():
        response.headers[key] = value
    formats = available_formats()
    return {
        "datasets": [{"id": ds.id, "label": ds.label, "restricted": ds.restricted,
                      "columns": [{"name": c.name, "kind": c.kind} for c in ds.columns],
                      "filters": [_filter_view(f) for f in ds.filters], "formats": formats}
                     for ds in DATASETS.values()],
        "formats": formats,
        "provenance_columns": list(PROVENANCE_COLUMNS),
    }


@router.get("", dependencies=ANALYST_READ_DEPENDENCIES)
def list_exports(request: Request, response: Response, limit: int = Query(MAX_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT),
                 db: Session = Depends(get_db)):
    _user, viewer = _viewer(request, db)
    rows = db.execute(lab_exports.visible_exports_query(viewer).order_by(LabExport.id.desc()).limit(limit)).scalars().all()
    for key, value in _PRIVATE_HEADERS.items():
        response.headers[key] = value
    return {"exports": [lab_exports.export_view(r) for r in rows], "limit": limit}


def _visible_export(db: Session, viewer, export_id: int) -> Optional[LabExport]:
    return db.execute(lab_exports.visible_exports_query(viewer).where(LabExport.id == int(export_id))
                      ).scalar_one_or_none()


@router.get("/{export_id}", dependencies=ANALYST_READ_DEPENDENCIES)
def get_export(request: Request, export_id: int = Path(..., ge=1, le=2_147_483_647), db: Session = Depends(get_db)):
    _user, viewer = _viewer(request, db)
    row = _visible_export(db, viewer, export_id)
    if row is None:  # missing and someone else's look identical (T-15.1-108)
        return _unavailable()
    return JSONResponse(content=lab_exports.export_view(row), headers=_PRIVATE_HEADERS)


@router.get("/{export_id}/download", dependencies=ANALYST_READ_DEPENDENCIES)
def download_export(request: Request, export_id: int = Path(..., ge=1, le=2_147_483_647),
                    db: Session = Depends(get_db)):
    _user, viewer = _viewer(request, db)  # the role was re-checked by the route dependency on this request
    row = _visible_export(db, viewer, export_id)
    if row is None or row.mode != "queued":
        return _unavailable()
    if lab_exports.is_expired(row):
        return _coded(410, "export_expired", detail=True)
    if row.status == "failed":  # terminal: never looks like an export that is still being written
        return _coded(409, "export_failed", detail=True)
    if row.status != "done":
        return _coded(409, "export_not_ready", detail=True)
    try:
        path = lab_exports.token_path(row.file_token, row.file_ext or "csv")
    except lab_exports.InvalidToken:
        return _unavailable()
    if not path.is_file():  # the disk was wiped (deploy) before the 24 hours were up
        return _coded(410, "export_expired", detail=True)
    filename = lab_exports.export_filename(row.dataset, row.id, row.file_ext or "csv")
    headers = {**_DOWNLOAD_HEADERS, "Content-Disposition": f'attachment; filename="{filename}"'}
    writer_cls = WRITERS.get(row.file_ext or "csv", WRITERS["csv"])
    return FileResponse(path, media_type=writer_cls.content_type, headers=headers)
