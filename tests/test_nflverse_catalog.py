"""Phase 12 presentation catalog and metric registration parity."""

import pytest

from src.analytics.nfl.catalog import CATALOG, GROUPS, DIRECTIONS, PERIODS, floor_for
from tests._registries import restore_registries, snapshot_registries

KEYS = {
    "epa_per_dropback", "success_rate_dropback", "cpoe", "adot", "epa_per_rush", "success_rate_rush",
    "epa_per_target", "success_rate_target", "target_share", "air_yards_share", "wopr",
    "ngs_time_to_throw", "ngs_separation", "ngs_yac_above_expectation", "ngs_ryoe_per_att",
    "team_off_epa_per_play", "team_off_success_rate", "team_def_epa_per_play_allowed",
    "team_def_success_rate_allowed", "team_def_blitz_rate",
}


def test_catalog_keeps_the_twenty_phase12_keys():
    assert KEYS <= set(CATALOG) and len(KEYS) == 20


def test_entries_use_allowed_vocabularies():
    for e in CATALOG.values():
        assert e.group in GROUPS
        assert e.direction in DIRECTIONS
        assert set(e.periods) <= set(PERIODS)
        assert e.key == e.key.lower() and e.entity in ("player", "team")


def test_season_only_and_windowed_metrics():
    season_only = {"target_share", "air_yards_share", "wopr"} | {k for k in KEYS if k.startswith("ngs_")}
    for key in season_only:
        assert CATALOG[key].periods == ("season",), key
    windowed = {"epa_per_dropback", "cpoe", "adot", "epa_per_rush", "epa_per_target", "success_rate_rush"}
    windowed |= {k for k in KEYS if k.startswith("team_")}
    for key in windowed:
        assert {"l5", "l10"} <= set(CATALOG[key].periods), key


@pytest.mark.parametrize(
    "key,expected",
    [("cpoe", (100, 40, 20)), ("epa_per_target", (40, 16, 10)), ("epa_per_rush", (50, 20, 10))],
)
def test_floor_for(key, expected):
    assert (floor_for(key, "season"), floor_for(key, "l10"), floor_for(key, "l5")) == expected


def test_no_pressure_and_blitz_is_ftn():
    assert not any("pressure" in k for k in CATALOG)
    assert CATALOG["team_def_blitz_rate"].source_kind == "ftn"


@pytest.fixture
def registry():
    saved = snapshot_registries()
    from src.analytics import registry as reg
    reg.restore_state({"metrics": {}, "loaded": False})
    reg.ensure_loaded()
    yield reg
    restore_registries(saved)


def test_every_catalog_key_is_registered(registry):
    for key in KEYS:
        assert registry.get_metric(key).key == key


def test_definition_fields(registry):
    for key, entry in CATALOG.items():
        d = registry.get_metric(key)
        assert d.scope == "season" and d.sports == ("nfl",)
        assert d.entity_types == (entry.entity,)
        assert len(d.sources) == 1
        b = d.sources[0]
        assert (b.source_key, b.stale_after_seconds, b.freshness_job_type) == ("nflverse", 4 * 86400, "nflverse_check")
        assert d.definition_text.strip()
        assert d.min_sample == entry.season_floor


def test_blitz_definition_credits_ftn(registry):
    text = registry.get_metric("team_def_blitz_rate").definition_text
    assert "FTN" in text and "computed by NFL-Live" in text
