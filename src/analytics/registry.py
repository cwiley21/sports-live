"""Metric registry: definitions and preferred-source order live in code (D-06).

Changing the order of `sources` is a code change and must bump calc_version; leave
min_calc_version unchanged for an order-only change, raise it when the formula changes.

A metric key names ONE metric across many sources and is never source-prefixed. Phases 12-14 add
metrics by dropping a module into src/analytics/metrics/ that defines register().
"""
from __future__ import annotations

import dataclasses
import importlib
import logging
import pkgutil
import re
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

SCOPES = ("play", "game", "season")
ENTITY_TYPES = ("player", "team", "game", "lineup", "shot")
SPORTS = ("nfl", "nba", "mlb")
# source names that can never prefix a metric key (a key is one metric across many sources)
KNOWN_SOURCE_PREFIXES = frozenset({"espn", "odds_api", "nflverse", "sportradar", "nba_stats", "derived"})
DERIVED_SOURCE_LABELS: dict[str, str] = {"derived": "Derived by NFL Live"}

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class SourceBinding:
    source_key: str
    stale_after_seconds: int
    min_calc_version: int = 1
    freshness_job_type: Optional[str] = None


@dataclass(frozen=True)
class MetricDefinition:
    key: str
    label: str
    unit: str
    scope: str
    entity_types: tuple[str, ...]
    sports: tuple[str, ...]
    sources: tuple[SourceBinding, ...]  # ORDER = preferred order (D-06)
    calc_version: int
    definition_text: str
    min_sample: Optional[int] = None


_metrics: dict[str, MetricDefinition] = {}
_loaded = False
_loading = False


def _validate(defn: MetricDefinition) -> None:
    if not isinstance(defn.key, str) or not _KEY_RE.match(defn.key) or len(defn.key) > 80:
        raise ValueError(f"invalid metric key {defn.key!r} (lowercase, no dots)")
    if defn.key in _metrics:
        raise ValueError(f"duplicate metric {defn.key!r}")
    if not defn.sources:
        raise ValueError(f"{defn.key}: sources must not be empty")
    if not isinstance(defn.sources, tuple):
        raise ValueError(f"{defn.key}: sources must be a tuple")
    if not isinstance(defn.calc_version, int) or defn.calc_version < 1:
        raise ValueError(f"{defn.key}: calc_version must be a positive integer")
    seen = set()
    for binding in defn.sources:
        if not isinstance(binding, SourceBinding):
            raise ValueError(f"{defn.key}: sources must be SourceBinding instances")
        if not _KEY_RE.match(binding.source_key or "") or len(binding.source_key) > 40:
            raise ValueError(f"{defn.key}: invalid source_key {binding.source_key!r}")
        if binding.source_key in seen:
            raise ValueError(f"{defn.key}: duplicate source {binding.source_key!r}")
        seen.add(binding.source_key)
        if binding.stale_after_seconds <= 0:
            raise ValueError(f"{defn.key}: stale_after_seconds must be positive")
        if binding.min_calc_version < 1 or binding.min_calc_version > defn.calc_version:
            raise ValueError(f"{defn.key}: min_calc_version must be between 1 and calc_version")
    for source in seen | KNOWN_SOURCE_PREFIXES:
        if defn.key.startswith(source + "_"):
            raise ValueError(f"{defn.key}: metric keys are never source-prefixed ({source}_)")
    if defn.scope not in SCOPES:
        raise ValueError(f"{defn.key}: invalid scope {defn.scope!r}")
    if not defn.entity_types or not set(defn.entity_types) <= set(ENTITY_TYPES):
        raise ValueError(f"{defn.key}: invalid entity_types {defn.entity_types!r}")
    if not defn.sports or not set(defn.sports) <= set(SPORTS):
        raise ValueError(f"{defn.key}: invalid sports {defn.sports!r}")
    if defn.min_sample is not None and defn.min_sample < 0:
        raise ValueError(f"{defn.key}: min_sample must be non-negative")


def register_metric(defn: MetricDefinition) -> MetricDefinition:
    _validate(defn)
    _metrics[defn.key] = defn
    return defn


def get_metric(key: str) -> MetricDefinition:
    ensure_loaded()
    return _metrics[key]


def all_metrics() -> list[MetricDefinition]:
    ensure_loaded()
    return list(_metrics.values())


def is_order_only_bump(old: MetricDefinition, new: MetricDefinition) -> bool:
    """True when the same bindings (including min_calc_versions) are only reordered and/or
    calc_version moved, with every other field unchanged."""
    if old.key != new.key:
        return False
    if sorted(old.sources, key=lambda b: b.source_key) != sorted(new.sources, key=lambda b: b.source_key):
        return False
    if old.sources == new.sources and old.calc_version == new.calc_version:
        return False
    normalized = dataclasses.replace(new, sources=old.sources, calc_version=old.calc_version)
    return normalized == old


def ensure_loaded() -> None:
    """Import every module in src.analytics.metrics and call its register() once.

    A module that fails to import or register is logged and skipped; discovery still completes
    once, so a retry cannot re-register the good modules and raise "duplicate key" (LO-01).
    """
    global _loaded, _loading
    if _loaded or _loading:
        return
    _loading = True
    try:
        import src.analytics.metrics as pkg

        for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda i: i.name):
            try:
                module = importlib.import_module(f"{pkg.__name__}.{info.name}")
                register = getattr(module, "register", None)
                if register is None:
                    logger.debug("metric module %s defines no register(); skipped", info.name)
                    continue
                register()
            except Exception:
                logger.exception("metric module %s failed to register; skipped", info.name)
        _loaded = True
    finally:
        _loading = False


def snapshot_state() -> dict:
    return {"metrics": dict(_metrics), "loaded": _loaded}


def restore_state(state: dict) -> None:
    global _loaded
    _metrics.clear()
    _metrics.update(state["metrics"])
    _loaded = state["loaded"]
