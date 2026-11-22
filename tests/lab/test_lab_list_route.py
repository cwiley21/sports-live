"""GET /lab/model-versions `live_writer` block (decision 6 = A): upcoming games with no stored rating fit.

The seed league's unplayed games kick off in 2024, so each test moves the kickoffs it needs to be relative to
the real clock (the route reads the real "now").
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from src.config import settings
from src.lab import live
from src.lab.ratings import store
from tests._admin_helpers import add_user, bearer
from tests.lab._league import seed_league
from src.lab.defaults import DEFAULT_MODELS
from tests.lab._live_helpers import E1, G1, G2, MIN_TRAIN, done_backtest, history_odds, live_rows, make_version

MATCHUP = "nfl_gw_matchup_perf"
URL = "/lab/model-versions"


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    seed_league(lab_db)
    analyst = add_user(lab_db, "analyst_u", ["analyst"])
    return lab_db, lab_client, bearer(lab_db, analyst)


def _kickoff(db, game_id, when):
    db.execute(text("UPDATE nflverse_games SET kickoff_utc = :k WHERE game_id = :g"), {"k": when, "g": game_id})
    db.commit()


def _block(client, auth):
    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    return r.json()["live_writer"]


def _now():
    return datetime.now(timezone.utc)


def test_an_upcoming_game_without_a_fit_is_counted_and_listed(env):
    db, client, auth = env
    make_version(db, MATCHUP)
    soon = _now() + timedelta(days=3)
    _kickoff(db, G1, soon)
    _kickoff(db, G2, _now() + timedelta(days=20))               # beyond the horizon: not counted
    block = _block(client, auth)
    assert block["horizon_days"] == 8 and block["games_without_fit"] == 1
    assert len(block["missing_fit_weeks"]) == 1
    week = block["missing_fit_weeks"][0]
    assert (week["season"], week["week"], week["n_games"]) == (2024, 3, 1)
    assert abs(datetime.fromisoformat(week["first_kickoff_utc"]) - soon) < timedelta(seconds=1)


def test_storing_the_fit_clears_the_count(env):
    db, client, auth = env
    make_version(db, MATCHUP)
    _kickoff(db, G1, _now() + timedelta(days=3))
    _kickoff(db, G2, _now() + timedelta(days=4))
    assert _block(client, auth)["games_without_fit"] == 2
    assert store.ensure_fit(db, 2024, 3, min_plays=100) is not None
    block = _block(client, auth)
    assert block == {"horizon_days": 8, "games_without_fit": 0, "missing_fit_weeks": []}


def test_no_frozen_version_means_no_count(env):
    db, client, auth = env
    _kickoff(db, G1, _now() + timedelta(days=3))
    assert _block(client, auth)["games_without_fit"] == 0


def test_started_far_and_unmatched_games_are_not_counted(env):
    from src.models import Game
    db, client, auth = env
    make_version(db, MATCHUP)
    _kickoff(db, G1, _now() - timedelta(hours=1))                # started
    _kickoff(db, G2, _now() + timedelta(days=9))                 # beyond 8 days
    db.add(Game(espn_id="401000999", sport="nfl", season=2024, week=3, state="pre", completed=False,
                game_date=(_now() + timedelta(days=2)).replace(tzinfo=None),
                home_team_abbr="AAA", away_team_abbr="BBB"))     # an ESPN game with no nflverse match
    db.commit()
    assert _block(client, auth)["games_without_fit"] == 0
    db.execute(text("UPDATE games SET state = 'post', completed = true WHERE espn_id = :e"), {"e": "42024031"})
    _kickoff(db, G1, _now() + timedelta(days=2))                 # in the horizon but the ESPN game is not 'pre'
    assert _block(client, auth)["games_without_fit"] == 0


def test_the_role_gates_still_hold_on_the_list_route(env):
    db, client, auth = env
    assert client.get(URL).status_code == 401
    plain = add_user(db, "plain_u")
    assert client.get(URL, headers=bearer(db, plain)).status_code == 403


def test_the_writer_and_the_route_agree_on_a_missing_fit(env):
    db, client, auth = env
    make_version(db, MATCHUP)
    kickoff = (_now() + timedelta(days=3)).replace(microsecond=0)
    _kickoff(db, G1, kickoff)
    _kickoff(db, G2, _now() + timedelta(days=20))
    history_odds(db, E1, kickoff - timedelta(minutes=70))
    counts = live.write_live_predictions(db, kickoff - timedelta(minutes=55), min_train_rows=MIN_TRAIN)
    assert counts["skipped_no_fit"] == 1 and counts["written"] == 0 and live_rows(db) == []
    assert _block(client, auth)["games_without_fit"] == counts["skipped_no_fit"]
    store.ensure_fit(db, 2024, 3, min_plays=100)                  # the weekly refresh job stores the fit
    assert _block(client, auth)["games_without_fit"] == 0
    again = live.write_live_predictions(db, kickoff - timedelta(minutes=54), min_train_rows=MIN_TRAIN)
    assert again["skipped_no_fit"] == 0 and again["written"] == 1      # and the writer now writes the game


def _registry(client, auth):
    r = client.get(URL, headers=auth)
    assert r.status_code == 200
    return {e["model_key"]: e for e in r.json()["registry"]}


def test_registry_lists_every_model_with_null_latest_version_before_freeze(env):
    db, client, auth = env
    reg = _registry(client, auth)
    assert set(reg) == set(DEFAULT_MODELS)
    assert all(e["latest_version"] is None and e["backtest"] is None for e in reg.values())
    assert {"model_key", "display_name", "sport", "variant", "live_only"} <= set(reg[MATCHUP])


def test_registry_shows_the_done_backtest_and_latest_version(env):
    db, client, auth = env
    run_id = done_backtest(db, MATCHUP)
    make_version(db, MATCHUP, 2)
    entry = _registry(client, auth)[MATCHUP]
    assert entry["backtest"] == {"run_id": run_id, "n_predictions": 500}
    assert entry["latest_version"] == 2


def test_registry_route_still_rejects_anonymous_callers(env):
    assert env[1].get(URL).status_code == 401
