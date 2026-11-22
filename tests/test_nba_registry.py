"""NBA metric registry bindings are exact and independent of module load order (14-03, Pitfall 1)."""
import re

import pytest

from src.analytics import registry
from src.analytics.metrics import nba_advanced, nba_sportradar
from src.analytics.metrics.nba_sportradar_catalog import CATALOG
from src.nba_analytics import derive

SR, NS, DV = "sportradar", "nba_stats", "derived"

# Written out by hand from the plan so a change to the module is visible here.
SHARED = {k: (SR, NS, DV) for k in (
    "ts_pct", "efg_pct", "usage_pct", "team_off_rating", "team_def_rating", "team_net_rating",
    "team_efg_pct", "team_opp_efg_pct", "team_ts_pct")}
PHASE14_DERIVED = {k: (NS, DV) for k in ("ast_rate", "tov_rate", "pace", "team_tov_rate", "team_opp_tov_rate")}
PHASE14_NBA_ONLY = {k: (NS,) for k in (
    "onoff_on", "onoff_off", "onoff_diff", "lineup_net", "zone_fg_restricted_area", "zone_fg_paint_non_ra",
    "zone_fg_mid_range", "zone_fg_left_corner_3", "zone_fg_right_corner_3", "zone_fg_above_break_3",
    "zone_fg_backcourt")}
OTHER_CATALOG = {
    key: ((SR, DV) if (key == "team_possessions_pg" or entry.derived) else (SR,))
    for key, entry in CATALOG.items() if key not in SHARED
}
EXPECTED = {**SHARED, **OTHER_CATALOG, **PHASE14_DERIVED, **PHASE14_NBA_ONLY}


def _fresh():
    registry._metrics.clear()
    registry._loaded = True


@pytest.fixture
def reg():
    state = registry.snapshot_state()
    _fresh()
    yield registry
    registry.restore_state(state)


def _tuples():
    return {m.key: tuple(b.source_key for b in m.sources) for m in registry.all_metrics() if "nba" in m.sports}


def test_plan_covers_every_catalog_key_plus_phase14_keys():
    assert set(CATALOG) <= set(EXPECTED)
    assert len(EXPECTED) >= 27 and len(EXPECTED) == len(CATALOG) + len(PHASE14_DERIVED) + len(PHASE14_NBA_ONLY)


def test_ensure_loaded_registers_exact_tuples():
    state = registry.snapshot_state()
    try:
        registry._metrics.clear()
        registry._loaded = False
        registry.ensure_loaded()
        assert _tuples() == EXPECTED
    finally:
        registry.restore_state(state)


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_binding_tuple(reg, key):
    nba_advanced.register()
    assert tuple(b.source_key for b in registry.get_metric(key).sources) == EXPECTED[key]


def test_registration_order_independent(reg):
    nba_sportradar.register()
    nba_advanced.register()
    sportradar_first = _tuples()
    _fresh()
    nba_advanced.register()
    nba_sportradar.register()
    advanced_first = _tuples()
    assert sportradar_first == advanced_first == EXPECTED
    _fresh()
    nba_sportradar.register()  # alone, as the Phase 13 tests call it
    assert _tuples() == EXPECTED


def test_binding_values(reg):
    nba_advanced.register()
    ts = registry.get_metric("ts_pct").sources
    assert ts[0].stale_after_seconds == 10 * 86400 and ts[0].freshness_job_type == "sportradar_check"
    assert ts[1].stale_after_seconds == 10 * 86400 and ts[1].freshness_job_type == "nba_stats_check"
    assert ts[2].stale_after_seconds == 4 * 86400 and ts[2].freshness_job_type is None
    assert nba_sportradar.SPORTRADAR is nba_advanced.SPORTRADAR and nba_sportradar.DERIVED is nba_advanced.DERIVED


def test_register_twice_does_not_raise_or_duplicate(reg):
    nba_advanced.register()
    first = len(registry.all_metrics())
    nba_advanced.register()
    nba_sportradar.register()
    assert len(registry.all_metrics()) == first == len(EXPECTED)


def test_different_existing_bindings_raise_loudly(reg):
    sportradar_only = registry.MetricDefinition(
        key="ts_pct", label="True shooting %", unit="pct", scope="season", entity_types=("player",),
        sports=("nba",), sources=(nba_advanced.SPORTRADAR,), calc_version=1, definition_text="x")
    registry.register_metric(sportradar_only)
    with pytest.raises(ValueError, match="ts_pct"):
        nba_advanced.register()


def test_only_nba_sport_and_no_source_prefixed_keys(reg):
    nba_advanced.register()
    for m in registry.all_metrics():
        assert m.sports == ("nba",), m.key
        assert not m.key.startswith(("nba_stats_", "derived_")), m.key
        assert m.scope == "season" and m.calc_version == 1


def test_entity_types_and_units(reg):
    nba_advanced.register()
    for key in PHASE14_NBA_ONLY:
        m = registry.get_metric(key)
        if key.startswith("zone_fg_") or key == "lineup_net":
            assert m.entity_types == ("team", "player"), key
        else:
            assert m.entity_types == ("player",), key
    assert registry.get_metric("zone_fg_mid_range").unit == "pct"
    assert registry.get_metric("onoff_diff").unit == "rating"
    assert registry.get_metric("pace").entity_types == ("team",)
    assert registry.get_metric("ast_rate").entity_types == ("player",)


def test_definitions_present_and_derived_mention_formula(reg):
    nba_advanced.register()
    for m in registry.all_metrics():
        assert m.definition_text.strip(), m.key
        assert not re.search(r"\b(expected|projected|should)\b", m.definition_text, re.I), m.key
        if any(b.source_key == "derived" for b in m.sources):
            assert m.definition_text.endswith(f"calc v{derive.CALC_VERSION}"), m.key
    assert "FGA" in registry.get_metric("tov_rate").definition_text
    assert "0.44" in registry.get_metric("tov_rate").definition_text
    assert "possessions" in registry.get_metric("team_tov_rate").definition_text
    assert "possessions" in registry.get_metric("team_opp_tov_rate").definition_text
    assert "48" in registry.get_metric("pace").definition_text
    assert "assist" in registry.get_metric("ast_rate").definition_text.lower()
