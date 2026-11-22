"""Export service (plan 15.1-22, D-21, D-22, LAB-151-06): plan, write and serve CSV data pulls.

Learner notes
-------------
* `plan_export` validates everything and asks the database whether the result fits the inline limit (a LIMIT probe,
  never a full count). Small exports are rendered into bounded byte chunks and streamed to the browser; larger ones
  become a `lab_export` job (see src/lab/jobs.py) that writes a private temp file.
* CSV injection guard: a TEXT cell that starts with =, +, - or @ (or a tab or carriage return) gets a single quote
  prefix so a spreadsheet shows it as text instead of running it. Numbers and booleans are never touched.
* Every export starts with the dataset columns, then the provenance columns (_dataset, _source_table, _export_id,
  _exported_at, _filters), even when it has zero rows.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import func, select, text

from src.analytics.access import can_see_restricted, viewer_roles
from src.config.settings import settings
from src.jobs.runner import enqueue_job
from src.lab.export_datasets import DATASETS, Dataset, ExportError, validate_filters
from src.lab.export_writers import (  # noqa: F401  (re-exported)
    WRITERS, CapReached, csv_chunks, csv_header, format_cell, get_writer, guard_text)
from src.lab.runs import ACTOR_PREFIX, Viewer, can_view, lock_actor, visible_runs_query
from src.models import LabExport, LabRun

logger = logging.getLogger(__name__)

FORMATS = tuple(WRITERS)
INLINE_CHUNK_ROWS = 500
OPEN_STATES = ("queued", "running")
MAX_OPEN_EXPORTS = 2

EXPORT_UNAVAILABLE = "export_unavailable"


class TooManyOpenExports(Exception):
    """The requester already has MAX_OPEN_EXPORTS queued or running exports."""


class InlineOverflow(Exception):
    """Rows arrived between the inline probe and the read, so the result no longer fits inline (SRV-WR-08).

    The caller rolls back (the export row was only flushed) and takes the queued path, so nothing is truncated."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---- CSV (the writer code lives in src/lab/export_writers.py; names re-exported for callers and tests) ----

def provenance(dataset: Dataset, filters: dict, export_id: int, exported_at: datetime) -> list:
    return [dataset.id, dataset.source_table(filters), int(export_id), exported_at.isoformat(),
            json.dumps(filters, sort_keys=True, separators=(",", ":"))]


# ---- planning -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ExportPlan:
    dataset: Dataset
    filters: dict
    fmt: str
    mode: str  # inline | queued


def actor_of(user) -> str:
    return f"{ACTOR_PREFIX}{user.id}"


def check_entitlement(db, user) -> None:
    """The requester must still hold analyst or admin (advanced metrics need the same privilege)."""
    if user is None or not can_see_restricted(viewer_roles(db, user)):
        raise ExportError("not_entitled", "")


def check_run_access(db, dataset: Dataset, filters: dict, viewer: Viewer) -> None:
    """A run-based export needs can_view on the run; a hidden run and a missing run fail the same way."""
    run_id = dataset.run_id_of(filters)
    if run_id is None:
        return
    row = db.execute(visible_runs_query(viewer).where(LabRun.id == int(run_id))).scalar_one_or_none()
    if not can_view(row, viewer):
        raise ExportError(EXPORT_UNAVAILABLE, "")


def viewer_for(db, user) -> Viewer:
    from src.core.roles import has_role
    return Viewer(actor=actor_of(user), is_admin=has_role(db, user, "admin"))


def probe_fits_inline(db, stmt) -> bool:
    limit = int(settings.lab_export_inline_max_rows)
    n = db.execute(select(func.count()).select_from(stmt.limit(limit + 1).order_by(None).subquery())).scalar()
    return int(n or 0) <= limit


def plan_export(db, user, dataset_id: Any, fmt: Any, filters: Any) -> ExportPlan:
    get_writer(fmt)  # raises format_unavailable for an unknown format or a missing library
    dataset = DATASETS.get(dataset_id) if isinstance(dataset_id, str) else None
    if dataset is None:
        raise ExportError("unknown_dataset", "dataset")
    clean = validate_filters(dataset, filters)
    check_entitlement(db, user)
    check_run_access(db, dataset, clean, viewer_for(db, user))
    mode = "inline" if probe_fits_inline(db, dataset.build(clean)) else "queued"
    return ExportPlan(dataset=dataset, filters=clean, fmt=fmt, mode=mode)


def export_filename(dataset_id: str, export_id: int, fmt: str = "csv") -> str:
    return f"{dataset_id}-{int(export_id)}.{fmt}"


# ---- inline path ----------------------------------------------------------------------------------------------

class _ChunkSink:
    """A write-only sink that keeps the bytes as a list of chunks (inline CSV)."""

    def __init__(self):
        self.chunks: list = []
        self.size = 0

    def write(self, data: bytes) -> int:
        self.chunks.append(bytes(data))
        self.size += len(data)
        return len(data)

    def tell(self) -> int:
        return self.size


def writer_for(fmt: str):
    # the CSV writer looks csv_chunks up in this module at call time so a patched generator is honoured
    if fmt == "csv":
        return get_writer(fmt, chunker=lambda *args: csv_chunks(*args))
    return get_writer(fmt)


def meta_for(dataset: Dataset, filters: dict, export_id: int, exported_at: datetime) -> dict:
    return {"dataset": dataset.id, "source_table": dataset.source_table(filters), "export_id": int(export_id),
            "exported_at": exported_at, "filters": filters,
            "prov": provenance(dataset, filters, export_id, exported_at)}


def new_stage_path() -> Path:
    base = export_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base / f"{TMP_PREFIX}{secrets.token_hex(8)}"


def run_inline_export(db, user, plan: ExportPlan) -> tuple:
    """Record the export, read its rows in bounded batches and return (export row, payload).

    The payload is a list of CSV byte chunks, or for Parquet the path of a staged temp file in EXPORT_DIR that the
    caller sends and then deletes. The row is written (mode inline, status done, row_count) and committed before
    this returns; the caller then closes the session, so no database work happens while bytes go to the browser.
    Raises InlineOverflow (nothing committed) when more than the inline limit of rows is read."""
    now = _now()
    export = LabExport(requested_by=actor_of(user), dataset=plan.dataset.id, format=plan.fmt,
                       filters_json=plan.filters, mode="inline", status="running", started_at=now)
    db.add(export)
    db.flush()
    limit = int(settings.lab_export_inline_max_rows)
    # limit + 1: one extra row means the data grew since the probe; never cut the export silently at `limit`
    stmt = plan.dataset.build(plan.filters).limit(limit + 1).execution_options(yield_per=INLINE_CHUNK_ROWS)
    counted = [0]

    def batches():
        for part in db.execute(stmt).partitions():
            counted[0] += len(part)
            if counted[0] > limit:
                raise InlineOverflow()
            yield part

    meta = meta_for(plan.dataset, plan.filters, export.id, now)
    writer = writer_for(plan.fmt)
    if plan.fmt == "csv":
        sink = _ChunkSink()
        size = writer.write(sink, plan.dataset, batches(), meta)
        payload: Any = sink.chunks
    else:
        stage = new_stage_path()
        try:
            fd = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                size = writer.write(fh, plan.dataset, batches(), meta)
        except BaseException:
            stage.unlink(missing_ok=True)
            raise
        payload = stage
    export.status = "done"
    export.row_count = counted[0]
    export.size_bytes = size
    export.finished_at = _now()
    db.commit()
    return export, payload


# ---- queued path ----------------------------------------------------------------------------------------------

JOB_TYPE = "lab_export"
TOKEN_RE = re.compile(r"^[0-9a-f]{64}$")
TMP_PREFIX = ".tmp-"
TMP_MAX_AGE_SECONDS = 3600
CAP_LOCK_KEY = 15122201  # pg_advisory_xact_lock key serializing the total-size check
EXPORT_LIMIT_LOCK_NS = 151182  # two-key advisory lock namespace for the per-actor open-export limit (SRV-WR-05)
WRITE_BATCH_ROWS = 5000

MSG_FAILED = "export failed"
MSG_CAP = "export cap reached"


class InvalidToken(ValueError):
    """A stored or supplied file token that is not 64 lowercase hex characters, or a path outside export_dir."""


def export_dir() -> Path:
    return Path(settings.export_dir)


def token_path(token: Any, ext: str = "csv") -> Path:
    """The file for a token. Only 64 hex characters and a known extension ever reach the filesystem (T-15.1-107)."""
    if not isinstance(token, str) or TOKEN_RE.fullmatch(token) is None or ext not in FORMATS:
        raise InvalidToken()
    base = export_dir().resolve()
    path = (base / f"{token}.{ext}").resolve()
    if path.parent != base:
        raise InvalidToken()
    return path


def open_export_count(db, actor: str) -> int:
    return int(db.execute(select(func.count()).select_from(LabExport).where(
        LabExport.requested_by == actor, LabExport.status.in_(OPEN_STATES))).scalar() or 0)


def enqueue_queued_export(db, user, plan: ExportPlan) -> LabExport:
    """Insert the queued export and its job in ONE transaction and commit. Raises TooManyOpenExports.

    The count and the insert run under a per-actor lock (SRV-WR-05): a double click cannot pass the limit twice."""
    actor = actor_of(user)
    lock_actor(db, EXPORT_LIMIT_LOCK_NS, actor)
    if open_export_count(db, actor) >= MAX_OPEN_EXPORTS:
        db.rollback()
        raise TooManyOpenExports()
    export = LabExport(requested_by=actor, dataset=plan.dataset.id, format=plan.fmt, filters_json=plan.filters,
                       mode="queued", status="queued")
    db.add(export)
    db.flush()
    job, _created = enqueue_job(db, None, JOB_TYPE, str(int(export.id)), max_attempts=1)
    export.job_id = int(job.id)
    db.commit()
    return export


def _iso(value) -> Optional[str]:
    return None if value is None else value.isoformat()


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def is_expired(export: LabExport, now: Optional[datetime] = None) -> bool:
    expires = _aware(export.expires_at)
    return export.status == "expired" or (export.status == "done" and expires is not None
                                          and expires <= (now or _now()))


def export_view(export: LabExport, *, now: Optional[datetime] = None) -> dict:
    status = "expired" if is_expired(export, now) else export.status
    downloadable = status == "done" and export.mode == "queued"
    return {"id": int(export.id), "dataset": export.dataset, "format": export.format, "mode": export.mode,
            "status": status, "row_count": export.row_count, "size_bytes": export.size_bytes,
            "error": export.error if status == "failed" else None,
            "filters": dict(export.filters_json or {}),
            "requested_at": _iso(export.created_at), "finished_at": _iso(export.finished_at),
            "expires_at": _iso(export.expires_at),
            "download_url": f"/lab/exports/{int(export.id)}/download" if downloadable else None}


def visible_exports_query(viewer: Viewer):
    q = select(LabExport)
    if not viewer.is_admin:
        q = q.where(LabExport.requested_by == viewer.actor)
    return q


def _set_failed(session_factory, export_id: int, message: str) -> None:
    with session_factory() as db:
        export = db.get(LabExport, export_id)
        if export is not None and export.status in ("queued", "running"):
            export.status = "failed"
            export.error = message
            export.finished_at = _now()
            db.commit()


def _requester(db, requested_by: str):
    from src.models import User
    if not isinstance(requested_by, str) or not requested_by.startswith(ACTOR_PREFIX):
        return None
    tail = requested_by[len(ACTOR_PREFIX):]
    if not tail.isascii() or not tail.isdigit():
        return None
    return db.get(User, int(tail))


def _write_file(db, dataset: Dataset, filters: dict, export_id: int, tmp: Path, now: datetime,
                fmt: str = "csv") -> tuple:
    """Stream the rows to `tmp`; return (row_count, size_bytes). Stops early if the file alone passes the cap."""
    meta = meta_for(dataset, filters, export_id, now)
    cap = int(settings.lab_export_max_total_bytes)
    counted = [0]
    stmt = dataset.build(filters).execution_options(yield_per=WRITE_BATCH_ROWS)

    def batches():
        for part in db.execute(stmt).partitions():
            counted[0] += len(part)
            yield part

    writer = writer_for(fmt)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        size = writer.write(fh, dataset, batches(), meta, cap=cap)
    return counted[0], size


def finalize_export(session_factory, export_id: int, tmp: Path, rows: int, size: int, now: datetime,
                    ext: str = "csv") -> None:
    """Cap check under an advisory lock, atomic rename to the opaque token, then mark the row done.

    SRV-WR-07: the cap counts every `done` row, expired or not, because a row only leaves `done` once cleanup has
    deleted its file; and the clock is read here, at finalize time, so a long job neither shortens its own 24-hour
    life nor measures the cap window from its start. `now` (the job start) is kept for the file's provenance only."""
    finalized_at = _now()
    with session_factory() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": CAP_LOCK_KEY})
        total = int(db.execute(select(func.coalesce(func.sum(LabExport.size_bytes), 0)).where(
            LabExport.status == "done", LabExport.mode == "queued")).scalar() or 0)
        if total + size > int(settings.lab_export_max_total_bytes):
            db.rollback()
            raise CapReached()
        export = db.get(LabExport, export_id)
        token = secrets.token_hex(32)
        final = token_path(token, ext)
        os.replace(tmp, final)
        try:
            export.status = "done"
            export.file_token = token
            export.file_ext = ext
            export.size_bytes = size
            export.row_count = rows
            export.finished_at = finalized_at
            export.expires_at = finalized_at + timedelta(hours=int(settings.lab_export_ttl_hours))
            db.commit()
        except Exception:
            db.rollback()
            final.unlink(missing_ok=True)
            raise


def run_export_job(session_factory, export_id: int, *, now: Optional[datetime] = None) -> str:
    """Run one queued export end to end (sync; the job handler calls this in a worker thread)."""
    now = now or _now()
    with session_factory() as db:
        export = db.get(LabExport, int(export_id))
        if export is None:
            return "missing"
        if export.status != "queued":
            return export.status
        export.status = "running"
        export.started_at = now
        db.commit()
        requested_by, dataset_id, raw_filters = export.requested_by, export.dataset, export.filters_json
        fmt = export.format
    tmp: Optional[Path] = None
    try:
        dataset = DATASETS.get(dataset_id)
        if dataset is None:
            raise ExportError("unknown_dataset", "dataset")
        writer_for(fmt)  # a format that became unavailable fails with its fixed code
        filters = validate_filters(dataset, raw_filters)
        with session_factory() as db:
            user = _requester(db, requested_by)
            check_entitlement(db, user)  # the role may have been revoked since the request
            check_run_access(db, dataset, filters, viewer_for(db, user))
            base = export_dir()
            base.mkdir(parents=True, exist_ok=True)
            tmp = base / f"{TMP_PREFIX}{secrets.token_hex(8)}"
            rows, size = _write_file(db, dataset, filters, int(export_id), tmp, now, fmt)
        finalize_export(session_factory, int(export_id), tmp, rows, size, now, writer_for(fmt).ext)
        return "done"
    except CapReached:
        _set_failed(session_factory, int(export_id), MSG_CAP)
    except ExportError as exc:
        _set_failed(session_factory, int(export_id), exc.code)
    except Exception:
        logger.exception("lab export %s failed", export_id)
        _set_failed(session_factory, int(export_id), MSG_FAILED)
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                logger.warning("could not remove temp export file")
    return "failed"


# ---- cleanup ----------------------------------------------------------------------------------------------------

def cleanup_expired(session_factory, now: Optional[datetime] = None) -> dict:
    """Delete expired files and orphaned temp files, mark the rows expired. Idempotent."""
    now = now or _now()
    expired = files = tmp_removed = 0
    with session_factory() as db:
        rows = db.execute(select(LabExport).where(
            LabExport.status == "done", LabExport.expires_at < now)).scalars().all()
        for row in rows:
            try:
                if row.file_token:
                    try:
                        token_path(row.file_token, row.file_ext or "csv").unlink()
                        files += 1
                    except FileNotFoundError:
                        pass
                row.status = "expired"
                expired += 1
            except (OSError, InvalidToken):
                logger.warning("could not delete expired export %s", row.id)
        db.commit()
    base = export_dir()
    if base.is_dir():
        cutoff = now.timestamp() - TMP_MAX_AGE_SECONDS
        for entry in base.iterdir():
            if entry.name.startswith(TMP_PREFIX) and entry.is_file():
                try:
                    if entry.stat().st_mtime < cutoff:
                        entry.unlink()
                        tmp_removed += 1
                except OSError:
                    logger.warning("could not remove orphan temp export file")
    return {"expired": expired, "files_deleted": files, "tmp_deleted": tmp_removed}
