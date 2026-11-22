"""ExperimentSpec validation matrix, determinism and catalog view tests (plan 15.1-11)."""
from __future__ import annotations

import copy

import pytest

from src.lab import spec as spec_mod
from src.lab.defaults import OPENING_KEY, _validate
from src.lab.pregame.catalog import CATALOG, FeatureDef, features_for
from src.lab.spec import (ExperimentSpec, SpecError, allowed_model_types, catalog_for, feature_family,
                          register_entity_catalog, restore_entity_catalogs, snapshot_entity_catalogs,
                          validate_spec)

SEEN_CODES: set = set()


def base(**over):
    d = {"sport": "nfl", "target": "home_win", "variant": "performance",
         "features": ["rest_diff", "elo_diff"], "first_test_season": 2019, "model_type": "logistic"}
    d.update(over)
    return d


def test_happy_path_defaults_filled():
    s = validate_spec(base())
    assert isinstance(s, ExperimentSpec)
    assert s.spec_version == 1
    assert s.params == {"C": 1.0, "l1_ratio": 0.0}
    assert s.features == ("elo_diff", "rest_diff")


def test_hash_stable_under_reordering_and_omitted_defaults():
    a = validate_spec(base())
    b = validate_spec({"model_type": "logistic", "first_test_season": 2019, "features": ["elo_diff", "rest_diff"],
                       "variant": "performance", "target": "home_win", "sport": "nfl",
                       "params": {"C": 1, "l1_ratio": 0.0}})
    assert a.canonical_json() == b.canonical_json()
    assert a.spec_hash == b.spec_hash
    assert a.model_key == "lab_" + a.spec_hash[:16]


def test_hash_changes_with_param_and_feature():
    a = validate_spec(base())
    assert validate_spec(base(params={"C": 2.0})).spec_hash != a.spec_hash
    assert validate_spec(base(features=["elo_diff"])).spec_hash != a.spec_hash


def test_to_model_def_registry_compatible():
    s = validate_spec(base())
    md = s.to_model_def()
    assert md.kind == "pipeline"
    assert md.feature_keys == ("elo_diff", "rest_diff")
    assert md.target == "home_win"
    assert md.recipe["family"] == "logistic" and md.recipe["params"] == {"C": 1.0, "l1_ratio": 0.0}
    assert all(k in CATALOG for k in md.feature_keys)
    assert not [k for k in md.feature_keys if CATALOG[k].uses_market]
    _validate({md.key: md})


BAD = [
    ("unknown_field", base(extra=1)),
    ("unknown_sport", base(sport="mlb")),
    ("unknown_target", base(target="spread")),
    ("target_unavailable", None),  # built in a dedicated test: the player catalog is now registered lazily
    ("stat_required", None),  # built in a dedicated test with a registered player catalog
    ("stat_invalid", base(stat="pts")),
    ("unknown_variant", base(variant="x")),
    ("unknown_feature", base(features=["nope"])),
    ("feature_sport_mismatch", base(features=["nba_elo_diff"])),
    ("market_in_performance", base(features=["elo_diff", OPENING_KEY])),
    ("blended_needs_market", base(variant="blended")),
    ("duplicate_feature", base(features=["elo_diff", "elo_diff"])),
    ("too_few_features", base(features=[])),
    ("too_many_features", base(features=[f"f{i}" for i in range(25)])),
    ("model_type_mismatch", base(model_type="linear")),
    ("model_type_mismatch", base(target="home_margin", model_type="logistic")),
    ("unknown_param", base(params={"alpha": 1.0})),
    ("param_out_of_range", base(params={"C": 1000.0})),
    ("param_out_of_range", base(params={"l1_ratio": 1.5})),
    ("param_type", base(params={"C": float("nan")})),
    ("param_type", base(params={"C": float("inf")})),
    ("param_type", base(params={"C": "1"})),
    ("param_type", base(model_type="lightgbm", params={"n_estimators": True})),
    ("param_type", base(model_type="lightgbm", params={"n_estimators": 10.5})),
    ("seasons_out_of_range", base(first_test_season=2017)),
    ("seasons_out_of_range", base(first_test_season=2019, last_season=2018)),
    ("seasons_out_of_range", base(first_test_season=2101)),
    ("season_span_too_long", base(first_test_season=2018, last_season=2030)),
]


@pytest.mark.parametrize("code,raw", [b for b in BAD if b[1] is not None])
def test_rejections(code, raw):
    with pytest.raises(SpecError) as ei:
        validate_spec(raw)
    assert ei.value.code == code
    SEEN_CODES.add(code)


def test_nba_min_season():
    with pytest.raises(SpecError) as ei:
        validate_spec(base(sport="nba", features=["nba_elo_diff"], first_test_season=2018))
    assert ei.value.code == "seasons_out_of_range"


def test_error_never_echoes_input():
    for raw in (base(features=["<script>"]), base(sport="<script>"), base(extra_field_x=1, **{"<script>": 1}),
                base(params={"<script>": 1}), base(model_type="<script>"), base(stat="<script>")):
        with pytest.raises(SpecError) as ei:
            validate_spec(raw)
        assert "<script>" not in str(ei.value) and "<script>" not in repr(ei.value)


@pytest.mark.parametrize("raw", [
    base(params={"l1_ratio": 0.5}),
    base(model_type="lightgbm"),
    base(target="home_margin", model_type="lightgbm"),
    base(target="total_points", model_type="lightgbm"),
    base(target="home_margin", model_type="ridge"),
    base(target="home_margin", model_type="lasso"),
    base(target="total_points", model_type="elastic_net"),
    base(target="total_points", model_type="linear"),
    base(sport="nba", features=["nba_elo_diff", "nba_rest_diff"]),
    base(sport="nba", target="total_points", features=["nba_elo_diff"], model_type="ridge"),
    base(variant="blended", features=[OPENING_KEY, "elo_diff"]),
])
def test_accepted(raw):
    s = validate_spec(raw)
    s.to_model_def()


def test_target_unavailable_when_the_entity_catalog_is_not_registered(monkeypatch):
    snap = snapshot_entity_catalogs()
    try:
        spec_mod.ENTITY_CATALOGS.pop("player", None)
        monkeypatch.setattr(spec_mod, "ensure_entity_catalog", lambda entity: None)
        with pytest.raises(SpecError) as ei:
            validate_spec(base(target="player_stat", stat="pts", sport="nba", features=["pl_stat_l5"],
                               model_type="linear"))
        assert ei.value.code == "target_unavailable"
        SEEN_CODES.add("target_unavailable")
    finally:
        restore_entity_catalogs(snap)


def test_stat_required_and_invalid_with_player_catalog():
    snap = snapshot_entity_catalogs()
    try:
        register_entity_catalog("player", lambda: {
            "pl_avg": FeatureDef(key="pl_avg", sport="nba", label="avg", sources=("x",), available_rule="r")})
        raw = base(sport="nba", target="player_stat", features=["pl_avg"], model_type="linear")
        with pytest.raises(SpecError) as ei:
            validate_spec(raw)
        assert ei.value.code == "stat_required"
        SEEN_CODES.add("stat_required")
        with pytest.raises(SpecError) as ei:
            validate_spec({**raw, "stat": "bogus"})
        assert ei.value.code == "stat_invalid"
        assert validate_spec({**raw, "stat": "pts"}).stat == "pts"
        with pytest.raises(SpecError) as ei:
            validate_spec({**raw, "stat": "pts", "features": ["pl_unknown"]})
        assert ei.value.code == "unknown_feature"
    finally:
        restore_entity_catalogs(snap)
    assert spec_mod.ENTITY_CATALOGS.get("player") is snap.get("player")


def test_every_code_covered():
    # runs after the parametrized rejections (file order); stat_required is added by its own test above
    expected = {c for c, _ in BAD}
    assert expected - SEEN_CODES == set()


def test_catalog_for_matches_features_for():
    assert {f["key"] for f in catalog_for("nfl", "home_win", "performance")} == set(features_for("nfl", "performance"))
    assert {f["key"] for f in catalog_for("nba", "home_margin", "blended")} == set(features_for("nba", "blended"))
    assert catalog_for("nfl", "home_win", "bogus") == []


def test_catalog_for_fields_and_families():
    rows = catalog_for("nfl", "home_win", "blended")
    names = {"key", "label", "family", "sources", "available_rule", "uses_market", "min_season"}
    assert all(set(r) == names for r in rows)
    fam = {r["key"]: r["family"] for r in rows}
    assert fam["elo_diff"] == "Ratings" and fam["roll_off_epa_l5_diff"] == "Form"
    assert fam["rest_diff"] == "Schedule" and fam["wx_temp_f"] == "Weather" and fam[OPENING_KEY] == "Market"
    assert feature_family("avail_x") == "Availability" and feature_family("zzz") == "Other"
    assert feature_family("nba_b2b_home") == "Schedule" and feature_family("nba_net_rtg_l10_diff") == "Form"


def test_allowed_model_types():
    assert allowed_model_types("home_win") == ("logistic", "lightgbm")
    assert allowed_model_types("total_points") == ("linear", "ridge", "lasso", "elastic_net", "lightgbm")


def test_stored_spec_revalidation_rejects_removed_feature(monkeypatch):
    stored = copy.deepcopy(validate_spec(base()).canonical_dict())
    assert validate_spec(stored).spec_hash == validate_spec(base()).spec_hash
    patched = {k: v for k, v in CATALOG.items() if k != "rest_diff"}
    monkeypatch.setitem(spec_mod.ENTITY_CATALOGS, "game", lambda: patched)
    with pytest.raises(SpecError) as ei:
        validate_spec(stored)
    assert ei.value.code == "unknown_feature"
