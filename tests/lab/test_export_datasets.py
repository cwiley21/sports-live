"""Export dataset allowlist and filter validation (plan 15.1-22)."""
import pytest

from src.lab.export_datasets import DATASETS, PROVENANCE_COLUMNS, ExportError, validate_filters
from tests.lab._league import seed_league

FIRST = ("games", "player_stats", "team_stats")


def test_the_first_three_datasets_are_registered():
    assert set(FIRST) <= set(DATASETS)
    assert PROVENANCE_COLUMNS == ("_dataset", "_source_table", "_export_id", "_exported_at", "_filters")


@pytest.mark.parametrize("ds_id", FIRST)
def test_filters_normalize_and_unknown_names_are_refused(ds_id):
    ds = DATASETS[ds_id]
    assert validate_filters(ds, None) == {}
    assert validate_filters(ds, {"season_from": 2023, "season_to": 2024}) == {"season_from": 2023, "season_to": 2024}
    with pytest.raises(ExportError) as exc:
        validate_filters(ds, {"drop_table": "x"})
    assert (exc.value.code, exc.value.field) == ("unknown_filter", "drop_table")


@pytest.mark.parametrize("raw,code,field", [
    ({"season_from": "2023"}, "invalid_filter_type", "season_from"),
    ({"season_from": True}, "invalid_filter_type", "season_from"),
    ({"season_from": 1800}, "filter_out_of_range", "season_from"),
    ({"season_to": 3000}, "filter_out_of_range", "season_to"),
    ({"season_from": 2024, "season_to": 2023}, "filter_out_of_range", "season_to"),
    ({"sport": "cricket"}, "filter_not_allowed", "sport"),
    ({"season_type": "PRE"}, "filter_not_allowed", "season_type"),
    ({"team": "A;DROP"}, "invalid_filter_value", "team"),
    ({"team": 5}, "invalid_filter_type", "team"),
])
def test_validation_matrix(raw, code, field):
    with pytest.raises(ExportError) as exc:
        validate_filters(DATASETS["games"], raw)
    assert (exc.value.code, exc.value.field) == (code, field)


def test_filters_must_be_an_object():
    with pytest.raises(ExportError) as exc:
        validate_filters(DATASETS["games"], ["a"])
    assert exc.value.code == "invalid_filters"


@pytest.mark.parametrize("ds_id", FIRST)
def test_select_columns_match_the_declared_columns_and_run(lab_db, ds_id):
    seed_league(lab_db)
    ds = DATASETS[ds_id]
    stmt = ds.build({})
    assert tuple(stmt.selected_columns.keys()) == ds.column_names
    lab_db.execute(stmt.limit(3)).all()


def test_games_filters_bind_values_not_sql(lab_db):
    league = seed_league(lab_db)
    ds = DATASETS["games"]
    rows = lab_db.execute(ds.build(validate_filters(ds, {"season_from": 2024, "team": "aaa"}))).all()
    assert rows and all(r.season == 2024 and "AAA" in (r.home_team, r.away_team) for r in rows)
    one = lab_db.execute(ds.build({"game_id": league.game_ids[0]})).all()
    assert len(one) == 1 and one[0].game_id == league.game_ids[0]
    assert lab_db.execute(ds.build({"sport": "mlb"})).all() == []
    assert ds.source_table({"sport": "nba"}) == "games"
    assert ds.source_table({}) == "nflverse_games"


# ---- plan 15.1-22 task 3: all eight datasets --------------------------------------------------------------

ALL = ("games", "player_stats", "team_stats", "advanced_metrics", "game_odds_history", "prop_history",
       "feature_snapshots", "model_predictions")
FORBIDDEN_NAMES = {"raw_json", "value_json", "source_ref", "artifact", "artifact_json", "fit_json", "features_json",
                   "spec_json", "extra_json", "metrics_json", "recipe_json", "secret", "password", "token",
                   "api_key", "email", "content_hash"}
SAMPLE_FILTERS = {"model_predictions": {"source": "run", "run_id": 1}}


def test_all_eight_datasets_are_registered():
    assert set(DATASETS) == set(ALL)


def test_no_dataset_exposes_restricted_or_internal_columns(lab_db):
    for ds_id in ALL:
        ds = DATASETS[ds_id]
        names = {n.lower() for n in ds.column_names}
        assert not names & FORBIDDEN_NAMES, ds_id
        assert not any("ftn" in n or "artifact" in n or n.endswith("_json") for n in names), ds_id
        sources = [ds.source_table(SAMPLE_FILTERS.get(ds_id, {}))]
        assert not any("ftn" in s for s in sources)
        stmt = ds.build(SAMPLE_FILTERS.get(ds_id, {"source": "run", "run_id": 1}) if ds_id == "model_predictions"
                        else {})
        sql = str(stmt.compile()).lower()
        assert "ftn" not in sql and "raw_json" not in sql and "value_json" not in sql
        # source_ref may appear only in a WHERE clause (the licensed-source exclusion), never in the select list
        selected = " ".join(str(c.compile()).lower() for c in stmt.selected_columns)
        assert "source_ref" not in selected and "ftn" not in selected and "value_json" not in selected


def test_advanced_metrics_always_carries_the_licensed_source_exclusion():
    """SRV-CR-01 static guard: every advanced_metrics query excludes FTN-derived and Sportradar trial rows."""
    from src.analytics.nfl.catalog import CATALOG
    from src.lab.export_datasets import EXCLUDED_SOURCE_KEYS, FTN_METRIC_KEYS
    ftn = {k for k, e in CATALOG.items() if e.source_kind == "ftn"}
    assert ftn and set(FTN_METRIC_KEYS) == ftn and "sportradar" in EXCLUDED_SOURCE_KEYS
    ds = DATASETS["advanced_metrics"]
    for f in ({}, {"source_key": "sportradar"}, {"metric_key": "team_off_rpo_rate", "sport": "nfl"}):
        compiled = ds.build(f).compile(compile_kwargs={"literal_binds": True})
        sql = str(compiled).lower()
        assert "analytics_values.source_ref not like '%:ftn:%'" in sql, f
        assert "sportradar" in sql and "team_off_play_action_rate" in sql, f
    # analytics_values is read by advanced_metrics only
    for ds_id in ALL:
        if ds_id != "advanced_metrics":
            assert "analytics_values" not in str(DATASETS[ds_id].build(SAMPLE_FILTERS.get(
                ds_id, {"source": "run", "run_id": 1}) if ds_id == "model_predictions" else {}).compile()).lower()


@pytest.mark.parametrize("ds_id", ALL)
def test_every_dataset_has_a_stable_order_and_matching_columns(lab_db, ds_id):
    ds = DATASETS[ds_id]
    f = {"source": "live", "model_version_id": 1} if ds_id == "model_predictions" else {}
    stmt = ds.build(f)
    assert tuple(stmt.selected_columns.keys()) == ds.column_names
    assert stmt._order_by_clauses, ds_id
    assert ds.order_note
    lab_db.execute(stmt.limit(1)).all()


def test_advanced_metrics_has_no_value_json_and_is_restricted():
    ds = DATASETS["advanced_metrics"]
    assert "value_json" not in ds.column_names and "source_ref" not in ds.column_names and ds.restricted


@pytest.mark.parametrize("raw,code,field", [
    ({}, "filter_required", "source"),
    ({"source": "bogus"}, "filter_not_allowed", "source"),
    ({"source": "default_backtest"}, "filter_required", "model_key"),
    ({"source": "default_backtest", "model_key": "not_a_model"}, "filter_not_allowed", "model_key"),
    ({"source": "run"}, "filter_required", "run_id"),
    ({"source": "run", "run_id": 1, "model_key": "x"}, "filter_not_allowed", "model_key"),
    ({"source": "live"}, "filter_required", "model_version_id"),
    ({"source": "live", "model_version_id": 1, "season_from": 2023}, "filter_not_allowed", "season_from"),
    ({"source": "run", "run_id": 0}, "filter_out_of_range", "run_id"),
])
def test_model_predictions_filter_rules(raw, code, field):
    with pytest.raises(ExportError) as exc:
        validate_filters(DATASETS["model_predictions"], raw)
    assert (exc.value.code, exc.value.field) == (code, field)


def test_model_predictions_accepts_a_registry_model_key():
    from src.lab.defaults import DEFAULT_MODELS
    key = next(iter(DEFAULT_MODELS))
    f = validate_filters(DATASETS["model_predictions"], {"source": "default_backtest", "model_key": key})
    assert f == {"source": "default_backtest", "model_key": key}


@pytest.mark.parametrize("ds_id,raw", [
    ("advanced_metrics", {"metric_key": "x'; DROP TABLE users;--"}),
    ("prop_history", {"fetched_from": "2024-13-45"}),
    ("prop_history", {"fetched_from": "1999-01-01"}),
    ("game_odds_history", {"fetched_from": "2024-02-01", "fetched_to": "2024-01-01"}),
    ("feature_snapshots", {"side": "middle"}),
])
def test_more_filter_refusals(ds_id, raw):
    with pytest.raises(ExportError):
        validate_filters(DATASETS[ds_id], raw)


def test_run_predictions_are_exported_only_for_a_done_run(lab_db):
    """ENG-WR-07: a failed run's partial predictions are never read, even if a row survived."""
    from src.models import LabRun, LabRunPrediction
    ds = DATASETS["model_predictions"]
    ids = {}
    for status in ("done", "failed"):
        r = LabRun(kind="backtest", model_key="m1", status=status, created_by="user:1")
        lab_db.add(r)
        lab_db.flush()
        lab_db.add(LabRunPrediction(run_id=r.id, game_id="G1", season=2024, block=1, y=1.0, p=0.6))
        ids[status] = int(r.id)
    lab_db.flush()
    assert len(lab_db.execute(ds.build({"source": "run", "run_id": ids["done"]})).all()) == 1
    assert lab_db.execute(ds.build({"source": "run", "run_id": ids["failed"]})).all() == []
