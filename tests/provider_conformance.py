"""Reusable provider-spec conformance (consumed by 11-22 and Phases 12-14).

assert_provider_spec_conformance(spec) validates static metadata against Settings field
metadata and, with exercise=True, invokes the SCORES / ANALYTICS ports with recording contexts.
Fake credential values only; no .env reads.
"""
from __future__ import annotations

import asyncio
import re

from src.config.settings import Settings
from src.providers import base, registry

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")
FAKE_SECRET = "FAKE-SECRET-VALUE-9f3a"


class RecordingContext:
    def __init__(self):
        self.costs: list = []

    async def before_request(self, cost: int = 0) -> None:
        self.costs.append(cost)


def _fields() -> dict:
    return Settings.model_fields


def _check_metadata(spec: base.ProviderSpec) -> None:
    assert _KEY_RE.match(spec.key or ""), f"bad key {spec.key!r}"
    assert spec.label and isinstance(spec.label, str)
    assert spec.pool and spec.breaker_name, "pool and breaker_name must be nonempty"
    assert spec.capabilities <= base.CAPABILITIES, "unknown capability"
    assert spec.sports and spec.sports <= set(base.SPORTS), "sports must be a nonempty subset"
    assert spec.access_class in base.ACCESS_CLASSES
    for alias in spec.aliases:
        assert _KEY_RE.match(alias) and alias != spec.key
    fields = _fields()
    if spec.enabled_setting is not None:
        assert spec.enabled_setting in fields, f"{spec.enabled_setting} is not a Settings field"
        assert fields[spec.enabled_setting].default is False, "optional provider flag must default False"
    for name in spec.credential_settings:
        assert name in fields, f"{name} is not a Settings field"
    if spec.budget_kind is not None:
        assert spec.budget_kind in base.BUDGET_KINDS and spec.budget_period in base.BUDGET_PERIODS
        if spec.budget_cap_setting is not None:
            assert spec.budget_cap_setting in fields
        for capability in spec.capabilities:
            cost = spec.request_costs.get(base.OPERATIONS[capability])
            assert isinstance(cost, int) and not isinstance(cost, bool) and cost > 0, "positive request cost"
    for capability in spec.capabilities:
        assert callable(getattr(spec.adapter, base.OPERATIONS[capability], None)), \
            f"{spec.key} advertises {capability} without a callable port"


def _check_secret_free(spec: base.ProviderSpec) -> None:
    """Build an isolated Settings with distinctive fake credentials and prove none leak."""
    values = {name: f"{FAKE_SECRET}-{name}" for name in spec.credential_settings}
    isolated = Settings.model_construct(**values)
    for name, value in values.items():
        assert getattr(isolated, name) == value
        for text in (repr(spec), str(spec), spec.label, spec.key, spec.pool, spec.breaker_name):
            assert value not in text and FAKE_SECRET not in text


def _check_registration(spec: base.ProviderSpec) -> None:
    """When registered, key and aliases resolve to this spec and re-registering is refused."""
    if spec.key not in registry._specs:
        return
    assert registry.get_provider(spec.key) is registry._specs[spec.key]
    for alias in spec.aliases:
        assert registry.get_provider(alias).key == spec.key
    try:
        registry.register_provider(spec)
    except ValueError:
        return
    raise AssertionError("duplicate registration was accepted")


async def _exercise(spec: base.ProviderSpec) -> None:
    adapter = spec.adapter
    for sport in sorted(spec.sports):
        if base.SCORES in spec.capabilities:
            ctx = RecordingContext()
            rows = await adapter.fetch_final_scores(sport, request_context=ctx)
            assert isinstance(rows, list)
            for row in rows:
                assert isinstance(row, base.FinalScore) and row.sport == sport
                assert isinstance(row.home_score, int) and isinstance(row.away_score, int)
                assert row.provider_game_key
        if base.ANALYTICS in spec.capabilities:
            ctx = RecordingContext()
            batch = await adapter.fetch_analytics(sport, partition_key="2025", cursor={}, request_context=ctx)
            assert isinstance(batch, base.AnalyticsBatch)
            assert isinstance(batch.rows, tuple) and isinstance(batch.next_cursor, dict)
            assert isinstance(batch.done, bool)
            for row in batch.rows:
                for name in ("metric_key", "source_key", "entity_key", "period_key", "available_at", "source_ref"):
                    assert row.get(name) is not None, f"analytics row missing {name}"
                assert row["sport"] == sport


def assert_provider_spec_conformance(spec: base.ProviderSpec, *, exercise: bool = True) -> None:
    _check_metadata(spec)
    _check_secret_free(spec)
    _check_registration(spec)
    if exercise and spec.capabilities & {base.SCORES, base.ANALYTICS}:
        asyncio.run(_exercise(spec))


def _row_count(db, model) -> int:
    from sqlalchemy import func, select
    return db.scalar(select(func.count()).select_from(model))


def assert_provider_end_to_end(spec, *, sample_record, metric, handler, value_in, session_factory=None) -> None:
    """Full onboarding check for a provider (Phases 12-14 reuse this).

    spec: the ProviderSpec (or a module exposing SPEC); sample_record: a linking ProviderRecord;
    metric: a MetricDefinition (registered here when absent); handler: a JobHandler for the
    provider; value_in: an AnalyticsValueIn for that metric. Asserts registration, routing off by
    default, link import through the service, one analytics write, one runner job, and that no
    settlement/placement table gained a row.
    """
    import tempfile
    from pathlib import Path

    from src.analytics import registry as analytics_registry
    from src.analytics import store
    from src.config import settings
    from src.jobs import registry as job_registry
    from src.jobs import runner
    from src.linking.service import link_record
    from src.models import Game, PlayerGameStat, Prediction, ProviderJob, TeamGameStat
    from src.providers import capabilities
    from tests._pgdb import file_engine, session_factory as make_factory

    spec = getattr(spec, "SPEC", spec)
    _check_metadata(spec)
    _check_registration(spec)
    assert registry.get_provider(spec.key) is spec, "provider is not registered"
    if spec.enabled_setting is not None and not getattr(settings, spec.enabled_setting):
        for sport in sorted(spec.sports):
            for capability in sorted(spec.capabilities):
                keys = [s.key for s in capabilities.routes_for(sport, capability)]
                assert spec.key not in keys, f"{spec.key} routed while {spec.enabled_setting} is off"

    factory = session_factory or make_factory(file_engine(Path(tempfile.mkdtemp(prefix="e2e-"))))
    guarded = (Game, PlayerGameStat, TeamGameStat, Prediction)
    with factory() as db:
        before = [_row_count(db, m) for m in guarded]

    with factory() as db:
        result = link_record(db, sample_record)
        assert result.link is not None and result.link.provider == spec.key
        db.commit()

    try:
        analytics_registry.get_metric(metric.key)
    except KeyError:
        analytics_registry.register_metric(metric)
    with factory() as db:
        written = store.write_value(db, value_in)
        assert written.inserted and written.version == 1
        db.commit()

    if job_registry.get_handler(getattr(handler, "provider", None), handler.job_type) is None:
        job_registry.register_handler(handler)
    with factory() as db:
        job, created = runner.enqueue_job(db, getattr(handler, "provider", None), handler.job_type, "e2e")
        db.commit()
        job_id = job.id
    ran = asyncio.run(runner.run_provider_jobs_once(factory))
    assert ran >= 1
    with factory() as db:
        assert db.get(ProviderJob, job_id).status == "succeeded"
        after = [_row_count(db, m) for m in guarded]
    assert after == before, "provider onboarding wrote to games/stats/predictions"
