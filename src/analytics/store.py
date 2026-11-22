"""Append-only versioned analytics value store (D-05).

Every source's value is a separate series keyed by (metric_key, calc_version, source_key, sport,
entity_type, entity_key, scope, period_key). A changed value inserts version+1; an identical value
inserts nothing. Rows are never modified or removed (database triggers also reject that).

The caller (job runner unit transaction) owns the transaction: this module never ends it, so rows
and the job cursor are saved together. A competing insert is retried once inside a savepoint.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.analytics import registry
from src.models import AnalyticsValue

MAX_VALUE_JSON_CHARS = 64 * 1024
_ENTITY_KEY_RES = {
    "player": re.compile(r"^(espn|canon):[A-Za-z0-9_.-]+$"),
    "team": re.compile(r"^(espn|canon):[A-Za-z0-9_.-]+$"),
    "game": re.compile(r"^(espn|canon):[A-Za-z0-9_.-]+$"),
    "lineup": re.compile(r"^lineup:[A-Za-z0-9_.-]+$"),
    "shot": re.compile(r"^shot:[A-Za-z0-9_.-]+$"),
}


@dataclass(frozen=True, kw_only=True)
class AnalyticsValueIn:
    metric_key: str
    source_key: str
    sport: str
    entity_type: str
    entity_key: str
    scope: str
    period_key: str
    value_num: Optional[float] = None
    value_text: Optional[str] = None
    value_json: Any = None
    sample_size: Optional[int] = None
    source_as_of: Optional[datetime] = None
    fetched_at: datetime
    available_at: datetime
    source_ref: Optional[str] = None
    job_id: Optional[int] = None


@dataclass(frozen=True)
class WriteResult:
    inserted: bool
    version: int
    reason: str  # "new" | "correction" | "unchanged"
    row_id: Optional[int]


def _naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _canonical_json(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise ValueError("value_json is not valid JSON") from exc
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("value_json is not serializable JSON") from exc


def content_hash(value_num: Optional[float], value_text: Optional[str], value_json: Any,
                 sample_size: Optional[int]) -> str:
    """sha256 over canonical JSON of the value payload; timestamps are not part of the hash."""
    payload = {
        "n": None if value_num is None else format(float(value_num), ".12g"),
        "t": value_text,
        "j": _canonical_json(value_json),
        "s": sample_size,
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _validate(v: AnalyticsValueIn, defn: registry.MetricDefinition) -> tuple[Optional[str], datetime, datetime]:
    if v.source_key not in {b.source_key for b in defn.sources}:
        raise ValueError(f"source {v.source_key!r} is not declared on metric {v.metric_key!r}")
    if v.sport not in defn.sports:
        raise ValueError(f"sport {v.sport!r} not allowed for metric {v.metric_key!r}")
    if v.entity_type not in defn.entity_types:
        raise ValueError(f"entity_type {v.entity_type!r} not allowed for metric {v.metric_key!r}")
    if v.scope != defn.scope:
        raise ValueError(f"scope {v.scope!r} not allowed for metric {v.metric_key!r}")
    pattern = _ENTITY_KEY_RES.get(v.entity_type)
    if pattern is None or not isinstance(v.entity_key, str) or not pattern.match(v.entity_key):
        raise ValueError(f"malformed entity_key {v.entity_key!r}")
    given = [x is not None for x in (v.value_num, v.value_text, v.value_json)]
    if sum(given) != 1:
        raise ValueError("exactly one of value_num, value_text, value_json must be set")
    if v.value_num is not None and (isinstance(v.value_num, bool) or not math.isfinite(float(v.value_num))):
        raise ValueError("value_num must be a finite number")
    if v.sample_size is not None and (isinstance(v.sample_size, bool) or v.sample_size < 0):
        raise ValueError("sample_size must be a non-negative integer")
    json_text = _canonical_json(v.value_json)
    if json_text is not None and len(json_text) > MAX_VALUE_JSON_CHARS:
        raise ValueError("value_json exceeds the size cap")
    available_at = _naive_utc(v.available_at)
    fetched_at = _naive_utc(v.fetched_at)
    if available_at is None:
        raise ValueError("available_at is required")
    if fetched_at is None:
        raise ValueError("fetched_at is required")
    return json_text, available_at, fetched_at


def _key_filters(v: AnalyticsValueIn, calc_version: int, period_key: str):
    return (
        AnalyticsValue.metric_key == v.metric_key,
        AnalyticsValue.calc_version == calc_version,
        AnalyticsValue.source_key == v.source_key,
        AnalyticsValue.sport == v.sport,
        AnalyticsValue.entity_type == v.entity_type,
        AnalyticsValue.entity_key == v.entity_key,
        AnalyticsValue.scope == v.scope,
        AnalyticsValue.period_key == period_key,
    )


def _latest(db: Session, v: AnalyticsValueIn, calc_version: int, period_key: str) -> Optional[AnalyticsValue]:
    stmt = (select(AnalyticsValue).where(*_key_filters(v, calc_version, period_key))
            .order_by(AnalyticsValue.version.desc()).limit(1))
    return db.execute(stmt).scalars().first()


def write_value(db: Session, v: AnalyticsValueIn, *, calc_version: Optional[int] = None) -> WriteResult:
    """Insert version 1 / version+1 / nothing. Never ends the caller's transaction."""
    try:
        defn = registry.get_metric(v.metric_key)
    except KeyError as exc:
        raise ValueError(f"unregistered metric {v.metric_key!r}") from exc
    json_text, available_at, fetched_at = _validate(v, defn)
    version_of_calc = defn.calc_version if calc_version is None else calc_version
    period_key = v.period_key or ""  # NULL would defeat the unique key (NULLs compare distinct)
    digest = content_hash(v.value_num, v.value_text, json_text, v.sample_size)

    for attempt in (0, 1):
        latest = _latest(db, v, version_of_calc, period_key)
        if latest is not None and latest.content_hash == digest:
            return WriteResult(False, latest.version, "unchanged", latest.id)
        version = 1 if latest is None else latest.version + 1
        row = AnalyticsValue(
            metric_key=v.metric_key, calc_version=version_of_calc, source_key=v.source_key, sport=v.sport,
            entity_type=v.entity_type, entity_key=v.entity_key, scope=v.scope, period_key=period_key,
            version=version, value_num=v.value_num, value_text=v.value_text, value_json=json_text,
            sample_size=v.sample_size, content_hash=digest, source_as_of=_naive_utc(v.source_as_of),
            fetched_at=fetched_at, available_at=available_at, job_id=v.job_id, source_ref=v.source_ref,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            if attempt == 1:
                raise
            if row in db:
                db.expunge(row)
            continue  # the savepoint rolled back; re-read the latest version once and retry
        return WriteResult(True, version, "new" if latest is None else "correction", row.id)
    raise AssertionError("unreachable")  # pragma: no cover


def _select_best(rows: list[AnalyticsValue], minimums: Optional[dict[str, int]]) -> list[AnalyticsValue]:
    minimums = minimums or {}
    best: dict[tuple, AnalyticsValue] = {}
    for row in rows:
        if row.calc_version < minimums.get(row.source_key, 1):
            continue
        group = (row.source_key, row.scope, row.period_key)
        current = best.get(group)
        if current is None or (row.calc_version, row.version) > (current.calc_version, current.version):
            best[group] = row
    return [best[g] for g in sorted(best)]


def _query(db: Session, *, sport: str, entity_type: str, entity_key: str, metric_key: str,
           period_key: Optional[str], scope: Optional[str], as_of: Optional[datetime]) -> list[AnalyticsValue]:
    stmt = select(AnalyticsValue).where(
        AnalyticsValue.sport == sport, AnalyticsValue.entity_type == entity_type,
        AnalyticsValue.entity_key == entity_key, AnalyticsValue.metric_key == metric_key,
    )
    if period_key is not None:
        stmt = stmt.where(AnalyticsValue.period_key == period_key)
    if scope is not None:
        stmt = stmt.where(AnalyticsValue.scope == scope)
    if as_of is not None:
        stmt = stmt.where(AnalyticsValue.available_at <= _naive_utc(as_of))
    return list(db.execute(stmt).scalars().all())


def latest_rows(db: Session, *, sport: str, entity_type: str, entity_key: str, metric_key: str,
                period_key: Optional[str] = None, scope: Optional[str] = None,
                min_calc_version_by_source: Optional[dict[str, int]] = None) -> list[AnalyticsValue]:
    """One row per source/scope/period: highest calc_version at or above that source's minimum,
    then highest version."""
    rows = _query(db, sport=sport, entity_type=entity_type, entity_key=entity_key, metric_key=metric_key,
                  period_key=period_key, scope=scope, as_of=None)
    return _select_best(rows, min_calc_version_by_source)


def rows_as_of(db: Session, *, sport: str, entity_type: str, entity_key: str, metric_key: str,
               as_of: datetime, period_key: Optional[str] = None, scope: Optional[str] = None,
               min_calc_version_by_source: Optional[dict[str, int]] = None) -> list[AnalyticsValue]:
    """Same shape as latest_rows, restricted to rows already available at `as_of`."""
    rows = _query(db, sport=sport, entity_type=entity_type, entity_key=entity_key, metric_key=metric_key,
                  period_key=period_key, scope=scope, as_of=as_of)
    return _select_best(rows, min_calc_version_by_source)
