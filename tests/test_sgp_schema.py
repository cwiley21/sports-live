"""SGP snapshot schema, nullable history and Alembic/model parity."""
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.core.migrations import upgrade_to_head
from src.models import Base, PlayerProp, Prediction, SGPPick
from tests._pgdb import pg_engine

SGP_PICK_NEW = ["stat_type", "line", "player_name", "player_espn_id", "leg_status",
                "actual_value", "void_reason", "settled_at"]
PRED_NEW = ["scoring_version", "resolved_at", "void_reason", "sgp_hits",
            "sgp_effective_legs", "sgp_total_multiplier"]


def _cols(eng, table):
    with eng.connect() as conn:
        return set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:table"
        ), {"table": table}).scalars())


def test_baseline_covers_sgp_snapshots_and_existing_lines():
    eng = pg_engine()
    assert set(SGP_PICK_NEW) <= _cols(eng, "sgp_picks")
    assert set(PRED_NEW) <= _cols(eng, "predictions")
    assert "line_spread" in _cols(eng, "predictions")


def test_nullable_history_preserved_by_idempotent_upgrade():
    """Retain legacy-row data/null invariants without retired startup repairs."""
    eng = pg_engine()
    with Session(eng) as db:
        pred = Prediction(game_id="g1", sport="nfl", game_name="A @ B",
                          prediction_type="sgp", pick="sgp", play_type="flex")
        props = [PlayerProp(game_id="g1", sport="nfl", player_id=str(i),
                            player_name=f"Player {i}", team="X", stat_type="player_points", line=10)
                 for i in (1, 2)]
        db.add_all([pred, *props])
        db.flush()
        db.add_all([SGPPick(prediction_id=pred.id, player_prop_id=prop.id, pick=pick)
                    for prop, pick in zip(props, ("more", "less"))])
        db.commit()
        prop_ids = [prop.id for prop in props]
        prediction_id = pred.id
    before = {t: _cols(eng, t) for t in ("sgp_picks", "predictions")}
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    with eng.connect() as conn:
        legs = conn.execute(text(
            "SELECT prediction_id, player_prop_id, pick, is_correct, " + ", ".join(SGP_PICK_NEW)
            + " FROM sgp_picks ORDER BY id")).all()
        predictions = conn.execute(text(
            "SELECT game_id, play_type, " + ", ".join(PRED_NEW) + " FROM predictions")).all()
    assert [tuple(r[:4]) for r in legs] == [
        (prediction_id, prop_ids[0], "more", None), (prediction_id, prop_ids[1], "less", None)]
    assert all(value is None for row in legs for value in row[4:])
    assert tuple(predictions[0][:2]) == ("g1", "flex")
    assert all(value is None for value in predictions[0][2:])
    assert before == {t: _cols(eng, t) for t in before}


def test_baseline_matches_model_column_sets():
    eng = pg_engine()
    for table in ("sgp_picks", "predictions"):
        assert _cols(eng, table) == set(Base.metadata.tables[table].columns.keys())
