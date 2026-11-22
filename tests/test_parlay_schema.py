"""Phase 7.2 parlay schema: table creation, leg defaults, cascade, legacy migration."""

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from src.core.migrations import upgrade_to_head
from tests._pgdb import pg_engine
from src.models import ParlayLeg, Prediction

LEG_COLS = {
    "id", "prediction_id", "sport", "game_id", "game_name", "game_start_time", "market",
    "pick", "line", "odds_at_pick", "decimal_at_pick", "leg_status", "void_reason",
    "home_score_final", "away_score_final", "settled_at",
    "placed_live", "odds_source", "odds_provider", "odds_as_of",
}
PARLAY_PRED_COLS = {"parlay_decimal_placed", "parlay_decimal_final"}



def _cols(eng, table):
    with eng.connect() as conn:
        return set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:table"
        ), {"table": table}).scalars())


def _session():
    eng = pg_engine()
    return sessionmaker(bind=eng)()


def _parlay():
    p = Prediction(prediction_type="parlay", sport="mixed", game_id="parlay",
                   game_name="Parlay", pick="2 legs", wager_amount=50)
    p.parlay_legs = [
        ParlayLeg(sport="nfl", game_id="401", market="moneyline", pick="KC",
                  odds_at_pick=-150, decimal_at_pick=1.667),
        ParlayLeg(sport="nba", game_id="401", market="spread", pick="BOS", line=-3.5,
                  odds_at_pick=-110, decimal_at_pick=1.909),
    ]
    return p


def test_baseline_has_parlay_legs_table():
    eng = pg_engine()
    assert _cols(eng, "parlay_legs") == LEG_COLS
    assert PARLAY_PRED_COLS <= _cols(eng, "predictions")


def test_parlay_round_trip_and_defaults():
    s = _session()
    s.add(_parlay())
    s.commit()
    p = s.query(Prediction).one()
    assert p.sport == "mixed" and p.parlay_decimal_placed is None
    assert sorted(l.sport for l in p.parlay_legs) == ["nba", "nfl"]
    assert {l.game_id for l in p.parlay_legs} == {"401"}
    assert all(l.leg_status == "pending" for l in p.parlay_legs)
    assert [l.line for l in p.parlay_legs if l.market == "spread"] == [-3.5]


def test_deleting_parlay_cascades_to_legs():
    s = _session()
    p = _parlay()
    s.add(p)
    s.commit()
    assert s.query(ParlayLeg).count() == 2
    s.delete(p)
    s.commit()
    assert s.query(ParlayLeg).count() == 0


def test_nullable_parlay_columns_survive_idempotent_upgrade():
    """The Alembic baseline preserves rows and nullable legacy snapshots."""
    eng = pg_engine()
    with sessionmaker(bind=eng)() as db:
        db.add(Prediction(game_id="g1", sport="nfl", game_name="A @ B",
                          prediction_type="moneyline", pick="KC"))
        db.commit()
    before = {t: _cols(eng, t) for t in ("predictions", "parlay_legs")}
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    assert PARLAY_PRED_COLS <= _cols(eng, "predictions")
    assert _cols(eng, "parlay_legs") == LEG_COLS
    assert before == {t: _cols(eng, t) for t in before}
    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT game_id, pick, parlay_decimal_placed, parlay_decimal_final FROM predictions"
        )).one()
    assert tuple(row) == ("g1", "KC", None, None)
