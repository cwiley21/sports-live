"""Phase 15 Wave A schema: tables, columns, types, constraints and the Alembic chain.

The test database is built by `alembic upgrade head` (tests/conftest.py), so these assertions
check what the migration really created, read back through the SQLAlchemy inspector and
information_schema rather than through the ORM.
"""
import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from src.core.migrations import alembic_config

NEW_TABLES = (
    "weather_forecasts", "player_status_snapshots", "pregame_feature_values", "rating_fits",
    "rating_values", "lab_runs", "backtest_predictions", "model_versions", "model_publications",
    "live_predictions", "live_prediction_grades",
)

NEW_GAME_COLUMNS = (
    "gametime", "kickoff_utc", "spread_line", "home_spread", "total_line", "home_moneyline",
    "away_moneyline", "roof", "surface", "stadium_id", "div_game", "home_rest", "away_rest",
)

UNIQUES = {
    "weather_forecasts": {("game_id", "lead_label")},
    "player_status_snapshots": {("label", "game_id", "player_id")},
    "pregame_feature_values": {("game_id", "side", "feature_key", "as_of")},
    "rating_fits": {("sport", "kind", "season", "week")},
    "backtest_predictions": {("run_id", "game_id")},
    "model_versions": {("model_key", "version")},
    "live_predictions": {("model_version_id", "game_id")},
    "live_prediction_grades": {("prediction_id",)},
}


@pytest.fixture
def insp(lab_db):
    return inspect(lab_db.get_bind())


def _col(insp, table, name):
    return next(c for c in insp.get_columns(table) if c["name"] == name)


def test_every_new_table_exists(insp):
    assert set(NEW_TABLES) <= set(insp.get_table_names())


def test_nflverse_games_has_the_thirteen_new_columns(insp):
    names = {c["name"] for c in insp.get_columns("nflverse_games")}
    assert set(NEW_GAME_COLUMNS) <= names
    assert len(NEW_GAME_COLUMNS) == 13
    # Observed game-day weather is knowable only after the game: never stored here (Pitfall 2).
    assert not {"temp", "wind"} & names


def test_kickoff_index_exists(insp):
    indexes = {tuple(i["column_names"]) for i in insp.get_indexes("nflverse_games")}
    assert ("kickoff_utc",) in indexes


@pytest.mark.parametrize("table", sorted(UNIQUES))
def test_unique_constraints(insp, table):
    found = {tuple(u["column_names"]) for u in insp.get_unique_constraints(table)}
    assert UNIQUES[table] <= found


def test_every_new_timestamp_column_is_timezone_aware(lab_db):
    rows = lab_db.execute(text(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema='public' AND data_type LIKE 'timestamp%' "
        "AND (table_name = ANY(:tables) OR (table_name='nflverse_games' AND column_name='kickoff_utc'))"
    ), {"tables": list(NEW_TABLES)}).all()
    assert rows, "no timestamp columns found"
    naive = [(t, c) for t, c, d in rows if d != "timestamp with time zone"]
    assert naive == []
    assert ("nflverse_games", "kickoff_utc", "timestamp with time zone") in rows
    assert ("backtest_predictions", "kickoff_utc", "timestamp with time zone") in rows


def test_live_prediction_grades_types_and_foreign_key(insp):
    assert isinstance(_col(insp, "live_prediction_grades", "id")["type"], sa.BigInteger)
    prediction_id = _col(insp, "live_prediction_grades", "prediction_id")
    assert isinstance(prediction_id["type"], sa.BigInteger)
    assert prediction_id["nullable"] is False
    fks = insp.get_foreign_keys("live_prediction_grades")
    assert len(fks) == 1
    assert fks[0]["constrained_columns"] == ["prediction_id"]
    assert fks[0]["referred_table"] == "live_predictions"
    assert fks[0]["referred_columns"] == ["id"]
    assert fks[0]["options"].get("ondelete") == "RESTRICT"
    uniques = {tuple(u["column_names"]) for u in insp.get_unique_constraints("live_prediction_grades")}
    assert ("prediction_id",) in uniques
    assert isinstance(_col(insp, "live_predictions", "id")["type"], sa.BigInteger)


@pytest.mark.parametrize("table,column,nullable", [
    ("model_versions", "created_by", False),
    ("model_publications", "published_by", False),
    ("model_publications", "retired_by", True),
    ("lab_runs", "created_by", True),
])
def test_actor_columns_are_varchar_60(insp, table, column, nullable):
    col = _col(insp, table, column)
    assert isinstance(col["type"], sa.String)
    assert col["type"].length == 60
    assert col["nullable"] is nullable


def test_lab_runs_job_id_is_a_nullable_integer_foreign_key(insp):
    col = _col(insp, "lab_runs", "job_id")
    assert isinstance(col["type"], sa.Integer) and not isinstance(col["type"], sa.BigInteger)
    assert col["nullable"] is True
    fks = [f for f in insp.get_foreign_keys("lab_runs") if f["constrained_columns"] == ["job_id"]]
    assert len(fks) == 1
    assert fks[0]["referred_table"] == "provider_jobs" and fks[0]["referred_columns"] == ["id"]


def test_market_fetched_at_is_nullable_timestamptz(lab_db, insp):
    """Decision 1: the fetch time of the odds observation behind market_prob."""
    assert _col(insp, "live_predictions", "market_fetched_at")["nullable"] is True
    data_type = lab_db.execute(text(
        "SELECT data_type FROM information_schema.columns "
        "WHERE table_name='live_predictions' AND column_name='market_fetched_at'"
    )).scalar_one()
    assert data_type == "timestamp with time zone"


def test_rating_values_cascade_with_their_fit(insp):
    fks = insp.get_foreign_keys("rating_values")
    assert [f["referred_table"] for f in fks] == ["rating_fits"]
    assert fks[0]["options"].get("ondelete") == "CASCADE"


def test_json_columns_are_jsonb(lab_db):
    types = dict(lab_db.execute(text(
        "SELECT table_name || '.' || column_name, udt_name FROM information_schema.columns "
        "WHERE table_schema='public' AND column_name LIKE '%\\_json' AND table_name = ANY(:tables)"
    ), {"tables": list(NEW_TABLES)}).all())
    assert types and set(types.values()) == {"jsonb"}


def test_alembic_chain_is_linear_and_chains_after_phase_14():
    """Decision 2: no database needed; read the script directory."""
    script = ScriptDirectory.from_config(alembic_config())
    assert len(script.get_heads()) == 1, script.get_heads()
    assert script.get_revision("p15_wave_a").down_revision == "p14_nba_analytics"
    assert script.get_heads() == ["p31_id_map"]
    assert script.get_revision("p31_id_map").down_revision == "p25_1_cov"
    assert script.get_revision("p25_1_cov").down_revision == "p22_nfl_data"
    assert script.get_revision("p22_nfl_data").down_revision == "p15_1_lab"
    assert script.get_revision("p15_1_lab").down_revision == "p15_1_provisional"
    assert script.get_revision("p15_1_provisional").down_revision == "p15_wave_a"


def test_model_publications_has_mode_and_retire_reason(insp):
    mode = _col(insp, "model_publications", "mode")
    assert isinstance(mode["type"], sa.String) and mode["type"].length == 12 and mode["nullable"] is False
    reason = _col(insp, "model_publications", "retire_reason")
    assert isinstance(reason["type"], sa.String) and reason["type"].length == 30 and reason["nullable"] is True
    checks = {c["name"] for c in insp.get_check_constraints("model_publications")}
    assert "ck_model_publications_mode_values" in checks
    from src.models import ModelPublication
    assert {"mode", "retire_reason"} <= set(ModelPublication.__table__.c.keys())


# ---- Phase 15.1 plan 12 -------------------------------------------------------------------------

def test_lab_run_and_version_columns(lab_db, insp):
    vis = _col(insp, "lab_runs", "visibility")
    assert vis["nullable"] is False and vis["type"].length == 8
    assert "private" in str(vis["default"])
    assert _col(insp, "lab_runs", "progress_json")["nullable"] is True
    assert isinstance(_col(insp, "lab_runs", "time_limit_seconds")["type"], sa.Integer)
    assert _col(insp, "model_versions", "artifact_json")["nullable"] is True
    for name in ("team_abbr", "position_abbr"):
        col = _col(insp, "player_status_snapshots", name)
        assert col["nullable"] is True and col["type"].length == 10


def test_visibility_check_rejects_other(lab_db):
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        with lab_db.begin_nested():
            lab_db.execute(text(
                "INSERT INTO lab_runs (kind, model_key, status, created_at, visibility) "
                "VALUES ('train', 'm', 'queued', now(), 'other')"
            ))


def test_visibility_defaults_private_for_orm_and_sql(lab_db):
    from src.models import LabRun
    run = LabRun(kind="train", model_key="m", status="queued")
    lab_db.add(run)
    lab_db.flush()
    assert run.visibility == "private"
    sql_id = lab_db.execute(text(
        "INSERT INTO lab_runs (kind, model_key, status, created_at) VALUES ('train','m','queued',now()) RETURNING id"
    )).scalar_one()
    assert lab_db.execute(text("SELECT visibility FROM lab_runs WHERE id=:i"), {"i": sql_id}).scalar_one() == "private"


def test_downgrade_reverses_every_upgrade_step():
    from pathlib import Path
    script = ScriptDirectory.from_config(alembic_config())
    src = Path(script.get_revision("p15_1_lab").path).read_text(encoding="utf-8")
    down = src.split("def downgrade")[1]
    for token in ("lab_prop_windows", "lab_exports", "live_value_grades", "live_value_predictions",
                  "lab_run_predictions", "artifact_json", "progress_json", "time_limit_seconds",
                  "visibility", "team_abbr", "position_abbr"):
        assert token in down, token


NEW_15_1_TABLES = {
    "lab_run_predictions": {"id", "run_id", "game_id", "entity_id", "season", "block", "kickoff_utc", "y", "y_hat",
                            "p", "p_market", "p_elo", "p_const", "extra_json"},
    "live_value_predictions": {"id", "model_version_id", "game_id", "entity_id", "pred_value", "line_value",
                               "line_source", "line_fetched_at", "features_json", "created_at"},
    "live_value_grades": {"id", "prediction_id", "actual_value", "abs_error", "sq_error", "line_abs_error", "graded_at"},
    "lab_exports": {"id", "requested_by", "dataset", "format", "filters_json", "mode", "status", "job_id",
                    "file_token", "file_ext", "row_count", "size_bytes", "error", "created_at", "started_at",
                    "finished_at", "expires_at"},
    "lab_prop_windows": {"id", "sport", "game_id", "label", "captured_at", "n_props"},
}

NEW_UNIQUES = {
    "lab_run_predictions": ("uq_lab_run_predictions_run_id_game_id_entity_id", ("run_id", "game_id", "entity_id")),
    "live_value_predictions": ("uq_live_value_predictions_model_version_id_game_id_entity_id",
                               ("model_version_id", "game_id", "entity_id")),
    "lab_prop_windows": ("uq_lab_prop_windows_sport_game_id_label", ("sport", "game_id", "label")),
}


@pytest.mark.parametrize("table", sorted(NEW_15_1_TABLES))
def test_new_15_1_table_exists_with_columns(insp, table):
    assert table in insp.get_table_names()
    assert {c["name"] for c in insp.get_columns(table)} == NEW_15_1_TABLES[table]


@pytest.mark.parametrize("table", sorted(NEW_UNIQUES))
def test_new_15_1_unique_constraint_names(insp, table):
    name, cols = NEW_UNIQUES[table]
    found = {u["name"]: tuple(u["column_names"]) for u in insp.get_unique_constraints(table)}
    assert found.get(name) == cols


def test_new_15_1_extra_keys_and_indexes(insp):
    assert ("file_token",) in {tuple(u["column_names"]) for u in insp.get_unique_constraints("lab_exports")}
    assert ("prediction_id",) in {tuple(u["column_names"]) for u in insp.get_unique_constraints("live_value_grades")}
    fk = insp.get_foreign_keys("live_value_grades")[0]
    assert fk["options"].get("ondelete") == "RESTRICT"
    assert ("requested_by", "status") in {tuple(i["column_names"]) for i in insp.get_indexes("lab_exports")}
    assert ("run_id",) in {tuple(i["column_names"]) for i in insp.get_indexes("lab_run_predictions")}


def test_p15_1_settings_defaults(monkeypatch):
    from src.config.settings import Settings
    monkeypatch.delenv("EXPORT_DIR", raising=False)
    s = Settings(_env_file=None)
    assert s.export_dir == "exports"
    assert s.lab_export_max_total_bytes == 200_000_000
    assert s.lab_export_ttl_hours == 24
    assert s.lab_export_inline_max_rows == 20000
    assert s.lab_prop_snapshot_enabled is False
    assert s.lab_prop_snapshot_marks_minutes == "1440,120,10"
    assert s.lab_prop_snapshot_max_calls_per_run == 12
    assert s.lab_train_timeout_seconds == 900
    names = [n for n in Settings.model_fields if "timeout_seconds" in n and n.startswith("lab_") and "weather" not in n]
    assert names == ["lab_train_timeout_seconds"]


def test_export_dir_reads_environment(monkeypatch):
    from src.config.settings import Settings
    monkeypatch.setenv("EXPORT_DIR", "D:/lab_exports")
    assert Settings(_env_file=None).export_dir == "D:/lab_exports"
