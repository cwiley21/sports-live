"""Fixture provider data path and reusable spec conformance (11-29)."""
import httpx
import pytest

from src.config import settings
from src.providers import base, capabilities, registry
from src.providers.base import AnalyticsBatch, FinalScore, NoopRequestContext
from tests import providers_fixture as pf

CTX = NoopRequestContext()


@pytest.fixture()
def installed():
    restore = pf.install()
    yield
    restore()


# ----------------------------------------------------------------------------- fixture providers

async def test_fixture_final_scores_ports(installed):
    a = registry.get_provider("fixture_a").adapter
    b = registry.get_provider("fixture_b").adapter
    ra = await a.fetch_final_scores("nfl", request_context=CTX)
    assert ra == [FinalScore("A-G1", "nfl", 27, 20, "AAA", "BBB")]
    assert await a.fetch_final_scores("nba", request_context=CTX) == []
    rb = await b.fetch_final_scores("nba", request_context=CTX)
    assert [(s.provider_game_key, s.home_score, s.away_score) for s in rb] == [("B-G2", 110, 101)]
    only = await b.fetch_final_scores("nfl", ["B-G1"], request_context=CTX)
    assert [s.provider_game_key for s in only] == ["B-G1"]
    assert b.corrections()[0]["away_score"] == 104
    assert b.reimport_records()[0]["provider_key"] == "B-500"


async def test_fixture_analytics_ports_and_cursor(installed):
    a = registry.get_provider("fixture_a").adapter
    batch = await a.fetch_analytics("nfl", partition_key="2025", cursor={}, request_context=CTX)
    assert isinstance(batch, AnalyticsBatch) and batch.done is True
    row = batch.rows[0]
    assert row["metric_key"] == "epa_per_play" and row["source_key"] == "fixture_a"
    assert row["available_at"] is not None and row["source_ref"].startswith("fixture_a:")
    assert batch.next_cursor == {"offset": 1}
    empty = await a.fetch_analytics("nfl", partition_key="1999", cursor={}, request_context=CTX)
    assert empty.rows == () and empty.done is True


async def test_fixture_via_capability_dispatch(installed, monkeypatch):
    seen = {}
    monkeypatch.setattr(httpx.AsyncClient, "send", lambda *a, **k: seen.setdefault("net", True))
    result = await capabilities.execute_operation("fixture_b", "fetch_final_scores", sport="nba")
    assert result and "net" not in seen


def test_fixture_install_restore_and_not_in_production():
    before = (sorted(s.key for s in registry.all_providers()), capabilities.route_keys("nfl", base.SCORES))
    restore = pf.install()
    assert {"fixture_a", "fixture_b"} <= {s.key for s in registry.all_providers()}
    assert capabilities.route_keys("nfl", base.ANALYTICS) == ("nflverse", "fixture_a", "fixture_b")
    restore()
    after = (sorted(s.key for s in registry.all_providers()), capabilities.route_keys("nfl", base.SCORES))
    assert before == after
    assert "fixture_a" not in after[0]
    assert capabilities.route_keys("nfl", base.ANALYTICS) == ("nflverse",)


def test_fixture_without_routes_and_restricted_access():
    restore = pf.install(register_routes=False, b_access_class="restricted")
    try:
        assert capabilities.route_keys("nfl", base.ANALYTICS) == ("nflverse",)
        assert registry.get_provider("fixture_b").access_class == "restricted"
        assert registry.get_provider("fixture_a").access_class == "public"
    finally:
        restore()


# ----------------------------------------------------------------------------- conformance helper

import dataclasses  # noqa: E402

from tests.provider_conformance import FAKE_SECRET, assert_provider_spec_conformance  # noqa: E402
from tests.test_capability_routing import espn  # noqa: E402,F401  (MockTransport ESPN fixture)


def test_production_specs_conform():
    for spec in registry.all_providers():
        assert_provider_spec_conformance(spec, exercise=False)


def test_fixture_specs_conform_with_ports_exercised(installed):
    for key in ("fixture_a", "fixture_b"):
        assert_provider_spec_conformance(registry.get_provider(key))


async def test_espn_ports_execute_through_mock_transport(espn):
    for sport in ("nfl", "nba", "mlb"):
        rows = await capabilities.execute_capability(sport, base.SCORES)
        assert rows and all(isinstance(r, FinalScore) and r.sport == sport for r in rows)


def _good():
    return pf.make_spec(pf.FixtureProviderA())


@pytest.mark.parametrize("change", [
    {"key": "Bad Key"},
    {"pool": ""},
    {"breaker_name": ""},
    {"capabilities": frozenset({"bogus"})},
    {"sports": frozenset()},
    {"sports": frozenset({"cricket"})},
    {"enabled_setting": "no_such_setting"},
    {"enabled_setting": "odds_api_key"},
    {"credential_settings": ("no_such_credential",)},
    {"capabilities": frozenset({base.BOX_SCORE})},
    {"budget_kind": "persisted_counter", "budget_period": "day", "request_costs": {"fetch_final_scores": 0}},
    {"access_class": "secret"},
])
def test_malformed_specs_fail(change):
    bad = dataclasses.replace(_good(), **change)
    with pytest.raises(AssertionError):
        assert_provider_spec_conformance(bad, exercise=False)


def test_flag_default_true_fails(monkeypatch):
    fields = type(settings).model_fields
    monkeypatch.setattr(fields["nflverse_enabled"], "default", True)
    bad = dataclasses.replace(_good(), enabled_setting="nflverse_enabled")
    with pytest.raises(AssertionError):
        assert_provider_spec_conformance(bad, exercise=False)


def test_secrets_never_in_repr_or_label():
    spec = dataclasses.replace(_good(), credential_settings=("odds_api_key",))
    assert_provider_spec_conformance(spec, exercise=False)
    leaky = dataclasses.replace(spec, label=f"{FAKE_SECRET}-odds_api_key")
    with pytest.raises(AssertionError):
        assert_provider_spec_conformance(leaky, exercise=False)


def test_wrong_shape_port_fails():
    class Bad(pf.FixtureProviderA):
        async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
            return [{"not": "a FinalScore"}]

    bad = pf.make_spec(Bad())
    with pytest.raises(AssertionError):
        assert_provider_spec_conformance(bad)


# ----------------------------------------------------------------------------- budget policy

class _Refused(Exception):
    pass


def _budgeted(adapter):
    return dataclasses.replace(
        pf.make_spec(adapter), key="fixture_budget", pool="fixture_budget", breaker_name="fixture_budget",
        budget_kind="persisted_counter", budget_period="day",
        request_costs={"fetch_final_scores": 3, "fetch_analytics": 5})


class _PagedAdapter(pf.FixtureProviderA):
    def __init__(self):
        super().__init__()
        self.requests = 0

    async def fetch_final_scores(self, sport, game_keys=None, *, request_context):
        for _ in range(3):  # three pages / retries
            await request_context.before_request()
            self.requests += 1
        return []


async def test_reservation_precedes_every_request_and_refusal_blocks():
    adapter = _PagedAdapter()
    spec = _budgeted(adapter)
    reserved = []

    async def reserve(provider, cost):
        reserved.append((provider, cost, adapter.requests))

    await capabilities.execute_operation(spec, "fetch_final_scores", reserve_budget=reserve, sport="nfl")
    assert reserved == [("fixture_budget", 3, 0), ("fixture_budget", 3, 1), ("fixture_budget", 3, 2)]

    adapter2 = _PagedAdapter()
    calls = []

    async def refuse_second(provider, cost):
        calls.append(cost)
        if len(calls) == 2:
            raise _Refused()

    with pytest.raises(_Refused):
        await capabilities.execute_operation(_budgeted(adapter2), "fetch_final_scores",
                                             reserve_budget=refuse_second, sport="nfl")
    assert adapter2.requests == 1 and len(calls) == 2


async def test_budgeted_without_resolver_is_rejected():
    with pytest.raises(ValueError):
        await capabilities.execute_operation(_budgeted(_PagedAdapter()), "fetch_final_scores", sport="nfl")
