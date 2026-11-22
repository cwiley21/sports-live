"""Registration, state and routing of the restricted Sportradar provider (settings via monkeypatch)."""
import pytest

from src.config.settings import settings
from src.providers import base, capabilities, registry
from tests.provider_conformance import assert_provider_spec_conformance


@pytest.fixture(autouse=True)
def _loaded():
    registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    registry.ensure_loaded()


def _spec():
    return registry.get_provider("sportradar")


def test_spec_fields():
    s = _spec()
    assert s.key == "sportradar" and s.label == "Sportradar (trial)"
    assert s.capabilities == frozenset({base.ANALYTICS})
    assert s.sports == frozenset({"nba"})
    assert s.enabled_setting == "sportradar_enabled"
    assert s.credential_settings == ("sportradar_api_key",)
    assert s.access_class == "restricted"
    assert s.pool == "sportradar" and s.breaker_name == "sportradar"
    assert s.budget_kind == "persisted_counter" and s.budget_period == "day"
    assert s.budget_cap_setting == "sportradar_daily_call_cap"
    assert dict(s.request_costs) == {"fetch_analytics": 1}


def test_conformance_and_no_secret_in_repr(monkeypatch):
    monkeypatch.setattr(settings, "sportradar_api_key", "FAKE-SECRET-0123456789abcdef")
    assert_provider_spec_conformance(_spec(), exercise=False)
    assert "FAKE-SECRET" not in repr(_spec())


def test_state_and_routes(monkeypatch):
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    monkeypatch.setattr(settings, "sportradar_api_key", None)
    # stats.nba.com shares the nba analytics route (Phase 14); keep it off so only sportradar is measured
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    assert registry.provider_state(_spec()) == base.ProviderState(False, False)
    assert capabilities.routes_for("nba", base.ANALYTICS) == []
    monkeypatch.setattr(settings, "sportradar_enabled", True)
    assert registry.provider_state(_spec()) == base.ProviderState(True, False)
    assert capabilities.routes_for("nba", base.ANALYTICS) == []
    monkeypatch.setattr(settings, "sportradar_api_key", "FAKE-SECRET-0123456789abcdef")
    assert registry.provider_state(_spec()) == base.ProviderState(True, True)
    assert [x.key for x in capabilities.routes_for("nba", base.ANALYTICS)] == ["sportradar"]


def test_not_routed_for_scores_or_other_sports(monkeypatch):
    monkeypatch.setattr(settings, "sportradar_enabled", True)
    monkeypatch.setattr(settings, "sportradar_api_key", "FAKE-SECRET-0123456789abcdef")
    for cap in (base.SCORES, base.BOX_SCORE, base.INJURIES, base.ROSTER):
        for sport in base.SPORTS:
            assert "sportradar" not in capabilities.route_keys(sport, cap)
    assert "sportradar" not in capabilities.route_keys("nfl", base.ANALYTICS)
