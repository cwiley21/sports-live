"""Insert-only tables reject UPDATE and DELETE at the database level (R-12, T-15-01, T-15-02).

Row-level triggers (not application code) enforce this, so any writer is blocked the same way.
Each failing statement runs inside a savepoint (`begin_nested`) so the aborted statement does not
poison the surrounding test transaction.
"""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


def _insert(db, sql, **params):
    return db.execute(text(sql + " RETURNING id"), params).scalar_one()


def _model_version(db, key="m_trigger", version=1):
    return _insert(
        db,
        "INSERT INTO model_versions (model_key, variant, sport, target, version, created_by, created_at) "
        "VALUES (:k, 'performance', 'nfl', 'home_win', :v, 'test', now())",
        k=key, v=version,
    )


def _live_prediction(db):
    return _insert(
        db,
        "INSERT INTO live_predictions (model_version_id, game_id, p_home, created_at) "
        "VALUES (:mv, '2023_01_BBB_AAA', 0.6, now())",
        mv=_model_version(db),
    )


def _grade(db):
    return _insert(
        db,
        "INSERT INTO live_prediction_grades (prediction_id, home_won, brier, logloss, graded_at) "
        "VALUES (:p, 1, 0.16, 0.51, now())",
        p=_live_prediction(db),
    )


def _weather(db):
    return _insert(
        db,
        "INSERT INTO weather_forecasts (game_id, lead_label, fetched_at, available_at, forecast_for, source) "
        "VALUES ('2023_01_BBB_AAA', 'T-3h', now(), now(), now(), 'test')",
    )


def _status(db):
    return _insert(
        db,
        "INSERT INTO player_status_snapshots (snapshot_at, label, game_id, player_id) "
        "VALUES (now(), 'T-60', '401000001', 7)",
    )


def _analytics(db):
    return _insert(
        db, "INSERT INTO analytics_values (fetched_at, available_at) VALUES (now(), now())",
    )


def _value_prediction(db):
    return _insert(
        db,
        "INSERT INTO live_value_predictions (model_version_id, game_id, pred_value, created_at) "
        "VALUES (:mv, '401000001', 21.5, now())",
        mv=_model_version(db),
    )


def _value_grade(db):
    return _insert(
        db,
        "INSERT INTO live_value_grades (prediction_id, actual_value, abs_error, sq_error, graded_at) "
        "VALUES (:p, 20, 1.5, 2.25, now())",
        p=_value_prediction(db),
    )


def _prop_window(db):
    return _insert(
        db,
        "INSERT INTO lab_prop_windows (sport, game_id, label, captured_at, n_props) "
        "VALUES ('nba', '401000001', 'open', now(), 10)",
    )


# table -> (insert helper, an UPDATE that would change one real column)
CASES = {
    "live_predictions": (_live_prediction, "UPDATE live_predictions SET p_home = 0.5 WHERE id = :id"),
    "live_prediction_grades": (_grade, "UPDATE live_prediction_grades SET brier = 0.1 WHERE id = :id"),
    "weather_forecasts": (_weather, "UPDATE weather_forecasts SET temp_f = 1 WHERE id = :id"),
    "player_status_snapshots": (_status, "UPDATE player_status_snapshots SET injury_status = 'x' WHERE id = :id"),
    "model_versions": (_model_version, "UPDATE model_versions SET target = 'x' WHERE id = :id"),
    "analytics_values": (_analytics, "UPDATE analytics_values SET value_num = 2 WHERE id = :id"),
    "live_value_predictions": (_value_prediction, "UPDATE live_value_predictions SET pred_value = 1 WHERE id = :id"),
    "live_value_grades": (_value_grade, "UPDATE live_value_grades SET abs_error = 0 WHERE id = :id"),
    "lab_prop_windows": (_prop_window, "UPDATE lab_prop_windows SET n_props = 1 WHERE id = :id"),
}
NEW_INSERT_ONLY = [name for name in CASES if name != "analytics_values"]


@pytest.mark.parametrize("table", list(CASES))
def test_insert_succeeds_then_update_and_delete_are_rejected(lab_db, table):
    insert_row, update_sql = CASES[table]
    row_id = insert_row(lab_db)  # a valid INSERT is allowed
    assert row_id is not None
    for statement in (update_sql, f"DELETE FROM {table} WHERE id = :id"):
        with pytest.raises(DBAPIError, match="append-only"):
            with lab_db.begin_nested():
                lab_db.execute(text(statement), {"id": row_id})
    # The row is intact after both rejected statements.
    assert lab_db.execute(text(f"SELECT count(*) FROM {table} WHERE id = :id"), {"id": row_id}).scalar_one() == 1


def _trigger_names(db, table):
    return set(db.execute(text(
        "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE NOT t.tgisinternal AND n.nspname = 'public' AND c.relname = :table"
    ), {"table": table}).scalars())


@pytest.mark.parametrize("table", NEW_INSERT_ONLY)
def test_new_tables_carry_their_no_mutation_trigger(lab_db, table):
    assert _trigger_names(lab_db, table) == {f"{table}_no_mutation"}


def test_analytics_values_keeps_the_baseline_triggers_and_gains_none(lab_db):
    """13.1's baseline created these; the Phase 15 revision verifies and never recreates them."""
    assert _trigger_names(lab_db, "analytics_values") == {
        "trg_analytics_values_no_update", "trg_analytics_values_no_delete",
    }


def test_shared_trigger_function_exists(lab_db):
    assert lab_db.execute(text(
        "SELECT count(*) FROM pg_proc WHERE proname = 'forbid_mutation'"
    )).scalar_one() == 1


def test_lab_exports_and_run_predictions_stay_mutable(lab_db):
    export_id = _insert(
        lab_db,
        "INSERT INTO lab_exports (requested_by, dataset, format, mode, status, created_at) "
        "VALUES ('t', 'x', 'csv', 'inline', 'queued', now())",
    )
    lab_db.execute(text("UPDATE lab_exports SET status = 'done' WHERE id = :i"), {"i": export_id})
    assert lab_db.execute(text("SELECT status FROM lab_exports WHERE id = :i"), {"i": export_id}).scalar_one() == "done"
    run_id = _insert(
        lab_db,
        "INSERT INTO lab_runs (kind, model_key, status, created_at) VALUES ('train','m','queued',now())",
    )
    pred_id = _insert(lab_db, "INSERT INTO lab_run_predictions (run_id, game_id) VALUES (:r, 'g1')", r=run_id)
    lab_db.execute(text("UPDATE lab_run_predictions SET y_hat = 2 WHERE id = :i"), {"i": pred_id})
    lab_db.execute(text("DELETE FROM lab_run_predictions WHERE id = :i"), {"i": pred_id})
    assert lab_db.execute(text("SELECT count(*) FROM lab_run_predictions")).scalar_one() == 0


def test_new_unique_keys_reject_duplicates(lab_db):
    from sqlalchemy.exc import IntegrityError
    _prop_window(lab_db)
    with pytest.raises(IntegrityError):
        with lab_db.begin_nested():
            _prop_window(lab_db)
