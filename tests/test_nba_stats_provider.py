"""Registration, gating and routing of the public stats.nba.com provider (settings via monkeypatch)."""
import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest

from src.analytics import access
from src.config.settings import settings
from src.providers import base, capabilities, registry
from src.providers.stats_nba import adapter as adapter_mod
from tests._nba_stats_helpers import load_fixture, mock_client, reset_http_state
from tests.provider_conformance import assert_provider_spec_conformance

FAKE_KEY = "FAKE-SECRET-0123456789abcdef"


@pytest.fixture(autouse=True)
def _loaded():
    registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    registry.ensure_loaded()


def _spec():
    return registry.get_provider("nba_stats")


def test_spec_fields():
    s = _spec()
    assert s.key == "nba_stats" and s.label == "stats.nba.com (unofficial)"
    assert s.capabilities == frozenset({base.ANALYTICS})
    assert s.sports == frozenset({"nba"})
    assert s.enabled_setting == "nba_stats_enabled"
    assert s.credential_settings == ()
    assert s.access_class == "public"
    assert s.pool == "nba_stats" and s.breaker_name == "nba_stats"
    assert s.budget_kind is None and s.budget_cap_setting is None and s.budget_period is None
    assert dict(s.request_costs) == {}


def test_conformance():
    assert_provider_spec_conformance(_spec(), exercise=False)


def test_default_state_is_disabled_and_needs_no_credentials(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    assert registry.provider_state(_spec()) == base.ProviderState(False, True)
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    assert registry.provider_state(_spec()) == base.ProviderState(True, True)


def test_disabled_provider_yields_no_routes(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    assert capabilities.routes_for("nba", base.ANALYTICS) == []
    monkeypatch.setattr(settings, "sportradar_enabled", True)
    monkeypatch.setattr(settings, "sportradar_api_key", FAKE_KEY)
    assert [x.key for x in capabilities.routes_for("nba", base.ANALYTICS)] == ["sportradar"]


def test_enabled_provider_routes_after_sportradar(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    assert [x.key for x in capabilities.routes_for("nba", base.ANALYTICS)] == ["nba_stats"]
    monkeypatch.setattr(settings, "sportradar_enabled", True)
    monkeypatch.setattr(settings, "sportradar_api_key", FAKE_KEY)
    assert [x.key for x in capabilities.routes_for("nba", base.ANALYTICS)] == ["sportradar", "nba_stats"]
    # the static table itself carries the order, independent of settings (D-03)
    assert capabilities.route_keys("nba", base.ANALYTICS) == ("sportradar", "nba_stats")


def test_routed_for_nba_analytics_only():
    for sport in base.SPORTS:
        for cap in base.CAPABILITIES:
            present = "nba_stats" in capabilities.route_keys(sport, cap)
            assert present == (sport == "nba" and cap == base.ANALYTICS), (sport, cap)


def test_source_access_class_is_public_not_the_restricted_default():
    assert access.source_access_class("nba_stats") == "public"
    assert access.source_label("nba_stats") == "stats.nba.com (unofficial)"
    assert access.source_access_class("sportradar") == "restricted"


def test_alias_free_and_no_secret_settings():
    assert _spec().aliases == ()
    assert "FAKE" not in repr(_spec())


def _install_client(monkeypatch, handler):
    @asynccontextmanager
    async def fake_upstream(*, timeout=5.0, provider="espn"):
        async with mock_client(handler) as client:
            yield client

    monkeypatch.setattr(adapter_mod, "upstream_client", fake_upstream)


def test_dispatch_returns_rows_when_enabled(monkeypatch):
    reset_http_state(monkeypatch)
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    body = load_fixture("player_advanced.json")
    _install_client(monkeypatch, lambda request: httpx.Response(200, json=body))
    batch = asyncio.run(capabilities.execute_capability(
        "nba", base.ANALYTICS, partition_key="season:2026:REG:leaguedashplayerstats", cursor=None))
    assert isinstance(batch, base.AnalyticsBatch) and batch.done is True
    assert [r["kind"] for r in batch.rows] == ["player_advanced"] * 3


def test_dispatch_when_disabled_is_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    with pytest.raises(base.CapabilityUnavailable):
        asyncio.run(capabilities.execute_capability(
            "nba", base.ANALYTICS, partition_key="season:2026:REG:leaguedashplayerstats", cursor=None))
    with pytest.raises(base.CapabilityUnavailable):  # naming the provider directly is gated too
        asyncio.run(capabilities.execute_operation(
            "nba_stats", "fetch_analytics", sport="nba",
            partition_key="season:2026:REG:leaguedashplayerstats", cursor=None))


@pytest.mark.parametrize("status", [403, 500])
def test_transient_failure_surfaces_as_capability_unavailable(monkeypatch, status):
    reset_http_state(monkeypatch)
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    _install_client(monkeypatch, lambda request: httpx.Response(status))
    with pytest.raises(base.CapabilityUnavailable) as err:
        asyncio.run(capabilities.execute_capability(
            "nba", base.ANALYTICS, partition_key="season:2026:REG:leaguedashplayerstats", cursor=None))
    assert err.value.causes and err.value.causes[0].startswith("nba_stats:")


def test_bad_payload_is_an_error_not_a_fallback(monkeypatch):
    """Schema drift is a data-shape error: it propagates (never silently falls through to nothing)."""
    reset_http_state(monkeypatch)
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    body = load_fixture("player_advanced.json")
    body["resultSets"][0]["headers"][0] = "RENAMED"
    _install_client(monkeypatch, lambda request: httpx.Response(200, json=body))
    with pytest.raises(ValueError, match="schema drift"):
        asyncio.run(capabilities.execute_capability(
            "nba", base.ANALYTICS, partition_key="season:2026:REG:leaguedashplayerstats", cursor=None))
