"""Persisted daily call cap for Sportradar: refusal happens before any network call."""
import asyncio
from datetime import datetime

import pytest

from src.config.settings import settings
from src.jobs import budget
from src.jobs.registry import BudgetRefused
from src.providers import capabilities, registry
from tests._pgdb import file_engine, session_factory
from tests.sportradar_fixture_provider import install_sportradar_fixtures

NOW = datetime(2026, 11, 12, 15, 0, 0)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def loaded():
    registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    registry.ensure_loaded()


def test_spec_budget_fields():
    s = registry.get_provider("sportradar")
    assert (s.budget_kind, s.budget_period, s.request_costs["fetch_analytics"]) == ("persisted_counter", "day", 1)
    b = budget.budget_for_provider("sportradar")
    assert isinstance(b, budget.PersistedCounterBudget) and b.period == "day"


def test_31st_call_refused_before_network(tmp_path, monkeypatch):
    fx = install_sportradar_fixtures(monkeypatch)
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 30)
    factory = session_factory(file_engine(tmp_path))
    resolver = budget.make_budget_resolver(factory, lambda: NOW)

    def call():
        return capabilities.execute_operation(
            "sportradar", "fetch_analytics", reserve_budget=resolver, sport="nba",
            partition_key="check:all", cursor={"date": "2026-11-11"})

    for _ in range(30):
        run(call())
    assert len(fx.calls) == 30
    with pytest.raises(BudgetRefused):
        run(call())
    assert len(fx.calls) == 30
    with factory() as db:
        st = budget.budget_status(db, "sportradar", NOW)
        assert (st.used, st.cap) == (30, 30)


def test_new_utc_day_resets(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 2)
    factory = session_factory(file_engine(tmp_path))
    b = budget.budget_for_provider("sportradar")
    for _ in range(2):
        run(b.reserve(factory, 1, NOW))
    with pytest.raises(BudgetRefused):
        run(b.reserve(factory, 1, NOW))
    nxt = datetime(2026, 11, 13, 0, 0, 1)
    run(b.reserve(factory, 1, nxt))
    with factory() as db:
        assert b.status(db, nxt).used == 1
        assert b.status(db, NOW).used == 2


@pytest.mark.parametrize("bad", [True, "30", 30.0, None])
def test_non_int_cap_rejected(tmp_path, monkeypatch, bad):
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", bad)
    assert budget._setting_cap("sportradar_daily_call_cap") is None
    factory = session_factory(file_engine(tmp_path))
    with pytest.raises(BudgetRefused):
        run(budget.budget_for_provider("sportradar").reserve(factory, 1, NOW))
