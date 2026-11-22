"""My Stats 'parlay' bucket."""
from datetime import datetime

import main
from tests.test_my_stats import WEEK_N, _pick, _setup


def test_parlay_bucket_separate_and_refund_excluded():
    _, db, user = _setup()
    main.get_or_create_bankroll(db, user, as_of=WEEK_N)
    _pick(db, user, "nfl", "moneyline", True, 100)
    _pick(db, user, "mixed", "parlay", True, 400, game_id="parlay")
    _pick(db, user, "mixed", "parlay", False, -100, game_id="parlay")
    _pick(db, user, "mixed", "parlay", None, 0, game_id="parlay")  # refund: excluded

    by = {b.type: b for b in main._build_my_stats(db, user).by_type}
    assert (by["parlay"].wins, by["parlay"].losses, by["parlay"].net_points) == (1, 1, 300)
    assert (by["moneyline"].wins, by["moneyline"].losses, by["moneyline"].net_points) == (1, 0, 100)
    assert (by["spread"].wins, by["spread"].losses) == (0, 0)
    assert (by["over_under"].wins, by["over_under"].losses) == (0, 0)


def test_parlay_bucket_present_when_empty():
    _, db, user = _setup()
    main.get_or_create_bankroll(db, user, as_of=WEEK_N)
    by = {b.type: b for b in main._build_my_stats(db, user).by_type}
    assert (by["parlay"].wins, by["parlay"].losses, by["parlay"].net_points) == (0, 0, 0)
