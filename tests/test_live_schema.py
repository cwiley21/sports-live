"""The PostgreSQL baseline preserves live columns, snapshots and upgrade idempotence."""

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from src.core.migrations import upgrade_to_head
from src.models import ParlayLeg, Prediction
from tests._pgdb import pg_engine

LIVE_COLS = {"placed_live", "odds_source", "odds_provider", "odds_as_of"}

KICKOFF = datetime(2026, 11, 1, 18, 0, 0)
AS_OF = datetime(2026, 11, 1, 19, 30, 15)


def _cols(eng, table):
    with eng.connect() as conn:
        return set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:table"
        ), {"table": table}).scalars())


def _session():
    eng = pg_engine()
    return sessionmaker(bind=eng)()


def _pred(pick="KC", ptype="moneyline", live=True, game_id="g1"):
    return Prediction(
        prediction_type=ptype, sport="nfl", game_id=game_id, game_name="A @ B", pick=pick,
        wager_amount=10, placed_live=live,
        odds_source="the_odds_api" if live else None,
        odds_provider="DraftKings" if live else None,
        odds_as_of=AS_OF if live else None,
        game_start_time=KICKOFF,
    )


def _leg(market="moneyline", pick="KC", live=True, game_id="g1"):
    return ParlayLeg(
        sport="nfl", game_id=game_id, market=market, pick=pick, odds_at_pick=-110,
        decimal_at_pick=1.909, game_start_time=KICKOFF, placed_live=live,
        odds_source="the_odds_api" if live else None,
        odds_provider="DraftKings" if live else None,
        odds_as_of=AS_OF if live else None,
    )


def test_baseline_has_live_columns():
    eng = pg_engine()
    assert LIVE_COLS <= _cols(eng, "predictions")
    assert LIVE_COLS <= _cols(eng, "parlay_legs")


def test_unset_live_columns_are_nullable_without_changing_existing_values():
    """The baseline retains the null snapshot semantics of pre-live records."""
    with _session() as session:
        pred = _pred(ptype="parlay", pick="1 leg", live=None)
        pred.parlay_legs = [_leg(live=None)]
        session.add(pred)
        session.commit()
        session.expire_all()
        got = session.query(Prediction).one()
        leg = session.query(ParlayLeg).one()
        assert got.pick == "1 leg" and leg.pick == "KC"
        assert (got.placed_live, got.odds_source, got.odds_provider, got.odds_as_of) == (None, None, None, None)
        assert (leg.placed_live, leg.odds_source, leg.odds_provider, leg.odds_as_of) == (None, None, None, None)


def test_upgrade_is_idempotent_and_preserves_live_records():
    eng = pg_engine()
    with _session() as session:
        pred = _pred()
        pred.parlay_legs = [_leg()]
        session.add(pred)
        session.commit()
        pred_id = pred.id
    before = (_cols(eng, "predictions"), _cols(eng, "parlay_legs"))
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    assert (_cols(eng, "predictions"), _cols(eng, "parlay_legs")) == before
    with _session() as session:
        pred = session.get(Prediction, pred_id)
        assert pred.pick == "KC" and pred.odds_as_of == AS_OF
        assert len(pred.parlay_legs) == 1 and pred.parlay_legs[0].odds_as_of == AS_OF


def test_live_round_trip():
    s = _session()
    p = _pred()
    p.parlay_legs = [_leg()]
    s.add(p)
    s.commit()
    s.expire_all()
    got = s.query(Prediction).one()
    assert got.placed_live is True
    assert (got.odds_source, got.odds_provider) == ("the_odds_api", "DraftKings")
    assert got.odds_as_of == AS_OF
    assert got.game_start_time == KICKOFF and got.game_start_time < got.odds_as_of
    leg = s.query(ParlayLeg).one()
    assert leg.placed_live is True
    assert (leg.odds_source, leg.odds_provider) == ("the_odds_api", "DraftKings")
    assert leg.odds_as_of == AS_OF
    assert leg.game_start_time == KICKOFF


def test_two_opposite_live_bets_same_game_allowed():
    s = _session()
    s.add_all([_pred(pick="KC"), _pred(pick="BUF")])
    s.commit()
    assert s.query(Prediction).count() == 2

    p1 = _pred(ptype="parlay", pick="2 legs", game_id="parlay")
    p1.parlay_legs = [_leg(market="spread", pick="KC")]
    p2 = _pred(ptype="parlay", pick="2 legs", game_id="parlay")
    p2.parlay_legs = [_leg(market="spread", pick="KC")]
    s.add_all([p1, p2])
    s.commit()
    assert s.query(ParlayLeg).filter_by(game_id="g1", market="spread").count() == 2


def test_mixed_pregame_and_live_legs_store_own_snapshot():
    s = _session()
    p = _pred(ptype="parlay", pick="2 legs", live=True, game_id="parlay")
    p.parlay_legs = [
        _leg(market="moneyline", pick="KC", live=False, game_id="g1"),
        _leg(market="spread", pick="BUF", live=True, game_id="g2"),
    ]
    s.add(p)
    s.commit()
    s.expire_all()
    legs = {l.game_id: l for l in s.query(ParlayLeg).all()}
    pre, live = legs["g1"], legs["g2"]
    assert pre.placed_live is False
    assert (pre.odds_source, pre.odds_provider, pre.odds_as_of) == (None, None, None)
    assert live.placed_live is True
    assert (live.odds_source, live.odds_provider, live.odds_as_of) == (
        "the_odds_api", "DraftKings", AS_OF)
