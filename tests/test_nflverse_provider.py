from src.providers import capabilities, registry
from src.providers.base import ANALYTICS, SCORES
from tests.provider_conformance import assert_provider_spec_conformance


def _load():
    registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    registry.ensure_loaded()
    return registry.get_provider("nflverse")


def test_provider_keys():
    _load()
    assert {p.key for p in registry.all_providers()} == {"espn", "nflverse", "odds_api", "sportradar", "nba_stats"}


def test_spec_fields():
    spec = _load()
    assert spec.capabilities == frozenset({ANALYTICS})
    assert spec.sports == frozenset({"nfl"})
    assert spec.access_class == "public"
    assert spec.credential_settings == ()
    assert spec.budget_kind is None
    assert spec.enabled_setting == "nflverse_enabled"


def test_routing_analytics_only():
    _load()
    assert "nflverse" in capabilities.route_keys("nfl", ANALYTICS)
    for sport in ("nfl", "nba", "mlb"):
        assert "nflverse" not in capabilities.route_keys(sport, SCORES)


def test_conformance_metadata():
    # exercise=False: the generic exercise calls fetch_analytics with partition "2025", which is
    # not a valid "<dataset>:<season>" nflverse partition (and must never reach the network).
    assert_provider_spec_conformance(_load(), exercise=False)
