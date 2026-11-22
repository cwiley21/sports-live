"""Per-provider budgets: persisted counter, provider-reported (read-only), resolver, runner deferral."""
import asyncio
import threading
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from src.jobs import budget, registry as job_registry, runner
from src.jobs.registry import BudgetRefused
from src.models import ProviderHealth, ProviderJob
from src.providers import capabilities, registry as provider_registry
from src.providers.base import SCORES, SPORTS, ProviderSpec
from tests._pgdb import file_engine, session_factory

NOW = datetime(2026, 11, 10, 12, 0, 0)


def run(coro):
    return asyncio.run(coro)


def _pc(cap, period="month", provider="pc_prov"):
    return budget.PersistedCounterBudget(provider, lambda: cap, period)


def _rows(factory):
    with factory() as s:
        return s.execute(text("SELECT provider, period_key, purpose, units_used FROM provider_budget_ledger")).fetchall()


def test_persisted_counter_refuses_at_cap(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    b = _pc(3)
    for _ in range(3):
        run(b.reserve(factory, 1, NOW))
    with pytest.raises(BudgetRefused) as exc:
        run(b.reserve(factory, 1, NOW))
    end = datetime(2026, 12, 1)
    assert exc.value.retry_after_seconds == int((end - NOW).total_seconds())
    assert _rows(factory) == [("pc_prov", "2026-11", "jobs", 3)]


def test_cost_must_be_positive(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    for bad in (0, -1):
        with pytest.raises(ValueError):
            run(_pc(3).reserve(factory, bad, NOW))
    assert _rows(factory) == []


def test_period_rollover(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    b = _pc(1)
    run(b.reserve(factory, 1, NOW))
    with pytest.raises(BudgetRefused):
        run(b.reserve(factory, 1, NOW))
    run(b.reserve(factory, 1, datetime(2026, 12, 1, 0, 0, 1)))  # new month starts at zero
    day = _pc(1, "day")
    run(day.reserve(factory, 1, NOW))
    with pytest.raises(BudgetRefused) as exc:
        run(day.reserve(factory, 1, NOW))
    assert exc.value.retry_after_seconds == 12 * 3600
    keys = {r[1] for r in _rows(factory)}
    assert keys == {"2026-11", "2026-12", "2026-11-10"}


def test_survives_simulated_restart(tmp_path):
    engine = file_engine(tmp_path)
    run(_pc(2).reserve(session_factory(engine), 2, NOW))
    engine.dispose()
    from src.core.db_engine import create_db_engine
    engine2 = create_db_engine(engine.url)
    with pytest.raises(BudgetRefused):
        run(_pc(2).reserve(session_factory(engine2), 1, NOW))


def test_two_connections_never_exceed_cap(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    b = _pc(1)
    results, barrier = [], threading.Barrier(2)

    def worker():
        barrier.wait()
        try:
            run(b.reserve(factory, 1, NOW))
            results.append("ok")
        except BudgetRefused:
            results.append("refused")

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["ok", "refused"]
    assert _rows(factory)[0][3] == 1


@pytest.mark.parametrize("cap", [None, 0, -5])
def test_nonpositive_cap_refuses(tmp_path, cap):
    factory = session_factory(file_engine(tmp_path))
    with pytest.raises(BudgetRefused):
        run(_pc(cap).reserve(factory, 1, NOW))
    assert _rows(factory) == []


def test_reservation_survives_job_failure(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    b = _pc(5)

    async def failing_fetch():
        await b.reserve(factory, 2, NOW)
        raise RuntimeError("fetch blew up after reservation")

    with pytest.raises(RuntimeError):
        run(failing_fetch())
    assert _rows(factory)[0][3] == 2  # fail closed: over-count, never under-count


def test_persisted_status_sums_current_period(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    b = _pc(10)
    run(b.reserve(factory, 3, NOW))
    with factory() as s:
        s.execute(text("INSERT INTO provider_budget_ledger (provider, period_key, purpose, units_used) "
                       "VALUES ('pc_prov', '2026-11', 'other', 2), ('pc_prov', '2026-10', 'jobs', 9)"))
        s.commit()
        assert b.status(s, NOW) == budget.BudgetStatus(used=5, cap=10, reported=False)
        assert b.status(s, NOW).to_dict() == {"used": 5, "cap": 10, "reported": False}


# ---- provider-reported (read-only)

def _reported(cap, reader):
    budget.register_usage_reader("rp_test", reader)
    return budget.ProviderReportedBudget("rp_test", lambda: cap)


def test_provider_reported_is_read_only(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    b = _reported(100, lambda: 10)
    run(b.reserve(factory, 5, NOW))
    run(b.reserve(factory, 90, NOW))  # 10 + 90 == cap is allowed
    with pytest.raises(BudgetRefused):
        run(b.reserve(factory, 91, NOW))
    assert _rows(factory) == []  # never writes the ledger


def test_unknown_usage_fails_closed(tmp_path):
    factory = session_factory(file_engine(tmp_path))

    def boom():
        raise RuntimeError("reader exploded")

    for reader in (lambda: None, boom, lambda: "12", lambda: True):
        b = _reported(100, reader)
        with pytest.raises(BudgetRefused):
            run(b.reserve(factory, 1, NOW))
        assert b.status() == budget.BudgetStatus(used=None, cap=100, reported=False)
    for cap in (0, -1, None):
        with pytest.raises(BudgetRefused):
            run(_reported(cap, lambda: 1).reserve(factory, 1, NOW))


def test_reported_status_when_usage_known():
    assert _reported(250, lambda: 40).status() == budget.BudgetStatus(used=40, cap=250, reported=True)


def test_alias_resolution():
    a = budget.budget_for_provider("the_odds_api")
    b = budget.budget_for_provider("live_odds_api")
    c = budget.budget_for_provider("odds_api")
    assert isinstance(a, budget.ProviderReportedBudget)
    assert a.provider == b.provider == c.provider == "odds_api"
    assert budget.budget_for_provider("espn") is None
    assert budget.budget_for_provider("no_such_provider") is None


def test_status_for_admin_panel(tmp_path):
    with session_factory(file_engine(tmp_path))() as s:
        assert budget.budget_status(s, "espn") is None
        st = budget.budget_status(s, "odds_api")
        assert st.reported is False and st.used is None  # LIVE_QUOTES_USAGE_ATTR is none
        assert st.cap == 250
        assert budget.budget_status(s, "live_odds_api").reported is False
        budget.register_usage_reader("the_odds_api", lambda: 77)
        assert budget.budget_status(s, "odds_api").to_dict() == {"used": 77, "cap": 250, "reported": True}


def test_budget_status_is_network_free_and_writes_nothing(tmp_path):
    factory = session_factory(file_engine(tmp_path))
    with factory() as s:
        budget.budget_status(s, "odds_api")
    assert _rows(factory) == []  # the autouse network block would have raised on any call


# ---- resolver, dispatch boundary and runner integration

class PagedAdapter:
    """Synthetic scores port: one outbound request (network spy) per page, reserving first."""

    def __init__(self, pages=3):
        self.pages = pages
        self.network_calls = 0

    async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
        for _ in range(self.pages):
            await request_context.before_request()
            self.network_calls += 1
        return []


@pytest.fixture
def paid(monkeypatch):
    """A persisted_counter provider 'bud_c' with cost 2 per request and a patchable cap."""
    provider_registry.ensure_loaded()
    adapter = PagedAdapter()
    provider_registry.register_provider(ProviderSpec(
        key="bud_c", label="Budgeted", capabilities=frozenset({SCORES}), sports=frozenset(SPORTS),
        pool="bud_c", breaker_name="bud_c", budget_kind="persisted_counter",
        budget_cap_setting="bud_c_cap", budget_period="day", adapter=adapter,
        request_costs={"fetch_final_scores": 2}))
    caps = {"bud_c_cap": 4}
    monkeypatch.setattr(budget, "_setting_cap", lambda name: caps.get(name))
    adapter.caps = caps
    return adapter


def test_resolver_reserves_persisted_and_ignores_unbudgeted(tmp_path, paid):
    factory = session_factory(file_engine(tmp_path))
    resolver = budget.make_budget_resolver(factory, lambda: NOW)
    assert run(resolver("espn", 1)) is None  # no budget: quiet
    assert run(resolver("bud_c", 2)) is None
    assert _rows(factory)[0][3] == 2


def test_dispatch_reserves_before_every_request_and_refusal_stops_the_next(tmp_path, paid):
    factory = session_factory(file_engine(tmp_path))
    resolver = budget.make_budget_resolver(factory, lambda: NOW)
    with pytest.raises(BudgetRefused):
        run(capabilities.execute_operation("bud_c", "fetch_final_scores", reserve_budget=resolver, sport="nfl"))
    assert paid.network_calls == 2  # cost 2, cap 4: two pages reserved, the third refused before network
    assert _rows(factory)[0][3] == 4


def test_budget_refusal_defers_job(tmp_path, paid):
    engine = file_engine(tmp_path)
    factory = session_factory(engine)

    class Handler:
        job_type = "bud_job"
        provider = None

        async def fetch(self, ctx):
            return await ctx.fetch_provider("fetch_final_scores", sport="nfl")

        def apply(self, ctx, db, unit):
            pass

    job_registry.register_handler(Handler())
    clock = lambda: NOW
    with factory() as s:
        job, _ = runner.enqueue_job(s, "bud_c", "bud_job", "nfl:bud_c", now=NOW)
        s.commit()
        job_id = job.id
        token = runner.claim_next(s, "w", NOW).lease_owner
    resolver = budget.make_budget_resolver(factory, clock)
    outcome = run(runner.run_job(factory, job_id, token, budget_resolver=resolver, now_fn=clock))
    assert outcome == "deferred"
    with factory() as s:
        j = s.get(ProviderJob, job_id)
        assert j.status == "queued" and (j.attempts or 0) == 0
        assert j.run_after > NOW
        assert j.run_after == NOW + timedelta(seconds=12 * 3600)
        assert s.query(ProviderHealth).count() == 0  # no health failure
    assert paid.network_calls == 2


def test_resolver_unknown_usage_defers_without_ledger_write(tmp_path, monkeypatch):
    factory = session_factory(file_engine(tmp_path))
    resolver = budget.make_budget_resolver(factory, lambda: NOW)
    with pytest.raises(BudgetRefused):
        run(resolver("the_odds_api", 1))
    assert _rows(factory) == []
