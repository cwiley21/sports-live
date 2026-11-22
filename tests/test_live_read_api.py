"""/my-predictions carries the live snapshot fields on straight picks and parlay legs (plan 10-04)."""
from datetime import datetime

import main
from src.models import ParlayLeg, Prediction
from tests.test_live_routes import (  # noqa: F401
    NOW, env, live_body, make_game, post, put,
)

FIELDS = ("placed_live", "odds_source", "odds_provider", "odds_as_of")


def _seed_legacy_straight(e):
    db = e.Session()
    user = main.get_or_create_dev_user(db)
    p = Prediction(game_id="old", sport="nfl", game_name="Old", prediction_type="moneyline", pick="HOM",
                   wager_amount=10.0, payout_multiplier=1.0, created_at=datetime(2026, 1, 1))
    p.users.append(user)
    db.add(p)
    db.commit()
    db.close()


def _seed_parlay(e):
    db = e.Session()
    user = main.get_or_create_dev_user(db)
    pred = Prediction(prediction_type="parlay", sport="mixed", game_id="parlay", game_name="P",
                      pick="2 legs", wager_amount=100.0, parlay_decimal_placed=3.0,
                      game_start_time=datetime(2026, 11, 3, 17, 0), created_at=datetime(2026, 2, 1))
    pred.users.append(user)
    db.add(pred)
    db.flush()
    common = dict(prediction_id=pred.id, sport="nfl", game_name="AWY @ HOM", market="moneyline",
                  pick="HOM", odds_at_pick=-110, decimal_at_pick=1.9, leg_status="pending",
                  game_start_time=datetime(2026, 11, 3, 17, 0))
    db.add(ParlayLeg(game_id="L1", placed_live=True, odds_source="the_odds_api",
                     odds_provider="DraftKings", odds_as_of=NOW, **common))
    db.add(ParlayLeg(game_id="L2", **common))
    db.commit()
    db.close()


def test_my_predictions_live_fields(env):
    put(env, "nfl", make_game())
    assert post(env, "nfl", live_body("moneyline", "HOM", -150)).status_code == 200
    _seed_legacy_straight(env)
    _seed_parlay(env)

    r = env.client.get("/my-predictions")
    assert r.status_code == 200, r.text
    preds = r.json()["predictions"]
    live = next(p for p in preds if p["game_id"] == "g1")
    assert live["placed_live"] is True and live["odds_source"] == "the_odds_api"
    assert live["odds_provider"] == "DraftKings" and live["odds_as_of"] == NOW.isoformat()

    legacy = next(p for p in preds if p["game_id"] == "old")
    assert all(legacy[k] is None for k in FIELDS)

    parlay = next(p for p in preds if p["prediction_type"] == "parlay")
    by_game = {leg["game_id"]: leg for leg in parlay["parlay_legs"]}
    assert by_game["L1"]["placed_live"] is True and by_game["L1"]["odds_provider"] == "DraftKings"
    assert by_game["L1"]["odds_source"] == "the_odds_api"
    assert by_game["L1"]["odds_as_of"] == NOW.isoformat()
    assert all(by_game["L2"][k] is None for k in FIELDS)
