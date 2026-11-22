from datetime import timedelta

from src.models import ParlayLeg, Prediction

from tests.test_resolution_job import NOW, _game, _run, _seed, env  # noqa: F401


def test_straight_resolver_ignores_parlay_rows(env):
    factory, st = env
    st["game"] = _game("post")
    straight_id, _ = _seed(factory)

    db = factory()
    parlay = Prediction(
        game_id="parlay", sport="mixed", game_name="Parlay: A @ B", prediction_type="parlay",
        pick="2 legs", confidence=0.5, wager_amount=100.0, payout_multiplier=2.5,
        game_start_time=NOW - timedelta(hours=10), scoring_version=3,
    )
    db.add(parlay)
    db.flush()
    db.add(ParlayLeg(
        prediction_id=parlay.id, sport="nfl", game_id="g1", market="moneyline", pick="HOM",
        odds_at_pick=150, decimal_at_pick=2.5, leg_status="pending",
        game_start_time=NOW - timedelta(hours=10),
    ))
    db.commit()
    parlay_id = parlay.id
    db.close()

    assert _run(factory) == 1

    db = factory()
    straight = db.get(Prediction, straight_id)
    assert straight.is_correct is True
    p = db.get(Prediction, parlay_id)
    assert p.is_correct is None
    assert p.points_awarded == 0
    assert p.resolved_at is None
    db.close()
