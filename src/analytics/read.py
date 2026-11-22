"""Read service: stored analytics values -> the status envelope (D-05, D-09).

Pages read this envelope from the DB only; a provider outage cannot block a page (D-09 /
criterion 1). Nothing here performs network I/O or writes.

Status per source: ok (fresh), stale, failed (a job failure newer than the last success), missing.
The first fresh source in the metric's preferred order wins; otherwise the first stale or failed
value is returned flagged; otherwise the envelope is missing. Restricted sources are skipped for
viewers without the analyst or admin role and never named or valued in the response.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from src.analytics import registry, store
from src.analytics.access import can_see_restricted, source_access_class, source_label
from src.linking.keys import parse_internal_key
from src.models import ProviderHealth


class MetricNotFound(Exception):
    pass


class InvalidEntity(Exception):
    pass


def _iso(value) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _value(row):
    if row.value_num is not None:
        return row.value_num
    if row.value_text is not None:
        return row.value_text
    if row.value_json is not None:
        try:
            return json.loads(row.value_json)
        except ValueError:
            return None
    return None


def _validate(defn, sport, entity_type, entity_key, scope) -> str:
    if sport not in defn.sports:
        raise InvalidEntity(f"sport {sport!r} not served by {defn.key}")
    if entity_type not in defn.entity_types:
        raise InvalidEntity(f"entity_type {entity_type!r} not served by {defn.key}")
    if entity_type in ("player", "team", "game"):
        try:
            parse_internal_key(entity_key)
        except ValueError as exc:
            raise InvalidEntity(str(exc)) from exc
    if not isinstance(entity_key, str) or not store._ENTITY_KEY_RES[entity_type].match(entity_key):
        raise InvalidEntity(f"malformed entity_key {entity_key!r}")
    if scope is not None and scope != defn.scope:
        raise InvalidEntity(f"scope {scope!r} not served by {defn.key}")
    return defn.scope


def _freshness(db: Session, binding, row, now: datetime) -> str:
    last = row.fetched_at
    failed = False
    if binding.freshness_job_type:
        health = db.get(ProviderHealth, (binding.source_key, binding.freshness_job_type))
        last = health.last_success_at if health is not None else None
        if health is not None and health.last_failure_at is not None and (
                last is None or health.last_failure_at > last):
            failed = True
    if failed:
        return "failed"
    if last is None:
        return "stale"
    return "ok" if (now - last).total_seconds() <= binding.stale_after_seconds else "stale"


def read_metric(db: Session, *, metric_key: str, sport: str, entity_type: str, entity_key: str,
                period_key: str, scope: Optional[str] = None, roles=frozenset(),
                now: Optional[datetime] = None) -> dict:
    now = now or datetime.utcnow()
    try:
        defn = registry.get_metric(metric_key)
    except KeyError as exc:
        raise MetricNotFound(metric_key) from exc
    effective_scope = _validate(defn, sport, entity_type, entity_key, scope)
    privileged = can_see_restricted(roles)

    rows = store.latest_rows(
        db, sport=sport, entity_type=entity_type, entity_key=entity_key, metric_key=metric_key,
        period_key=period_key or "", scope=effective_scope,
        min_calc_version_by_source={b.source_key: b.min_calc_version for b in defn.sources})
    by_source = {row.source_key: row for row in rows}

    visible, hidden = [], 0
    for binding in defn.sources:
        if source_access_class(binding.source_key) == "restricted" and not privileged:
            hidden += 1
            continue
        row = by_source.get(binding.source_key)
        status = "missing" if row is None else _freshness(db, binding, row, now)
        visible.append((binding, row, status))

    chosen = next((e for e in visible if e[2] == "ok"), None)
    if chosen is None:
        chosen = next((e for e in visible if e[1] is not None), None)

    def alt(entry):
        binding, row, status = entry
        return {"source": binding.source_key, "source_label": source_label(binding.source_key),
                "value": None if row is None else _value(row), "status": status,
                "as_of": _iso(row.source_as_of) if row is not None else None,
                "fetched_at": _iso(row.fetched_at) if row is not None else None}

    alternatives = [alt(e) for e in visible if e is not chosen]
    alternatives += [{"source": None, "source_label": None, "value": None, "status": "restricted",
                      "as_of": None, "fetched_at": None} for _ in range(hidden)]

    envelope = {
        "metric_key": defn.key, "definition_key": defn.key, "label": defn.label, "unit": defn.unit,
        "definition_text": defn.definition_text, "value": None, "source": None, "source_label": None,
        "status": "restricted" if hidden and chosen is None else "missing",
        "as_of": None, "fetched_at": None, "available_at": None, "calc_version": None,
        "registry_calc_version": defn.calc_version, "sample_size": None, "alternatives": alternatives,
    }
    if chosen is not None:
        binding, row, status = chosen
        envelope.update(
            value=_value(row), source=binding.source_key, source_label=source_label(binding.source_key),
            status=status, as_of=_iso(row.source_as_of), fetched_at=_iso(row.fetched_at),
            available_at=_iso(row.available_at), calc_version=row.calc_version, sample_size=row.sample_size)
    return envelope
