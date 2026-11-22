"""R-06 outlook additions over the API: mismatches, adjusted ratings, projection vs market, drivers, track.

Seeds the same 32-team league as tests/test_nflverse_api_teams.py plus a stored rating fit, odds and
backtest rows. The old outlook assertions are subset checks here; the old test file itself is untouched.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from src.analytics.nfl.windows import EDGE_SD
from src.api import nfl_players, nfl_teams
from src.lab.baselines.market import no_vig_home
from src.models import (
    Game, GameOddsHistory, LabRun, NflverseGame, NflverseTeamGame, ProviderJob, RatingFit, RatingValue,
)
from tests._nfl_api_helpers import NOW, all_keys, make_env
from tests.test_nflverse_team_queries import CODES, ESPN, assets as team_assets, seed as team_seed

AWAY, HOME = CODES[20], CODES[17]
URL = "/analytics/nfl/games/9001/outlook"
OLD_KEYS = {"tiles", "tape", "verdict", "t6", "away", "home", "game_id", "season", "season_type", "window",
            "windows", "games_completed", "pinned_keys", "attribution"}
NEW_KEYS = {"takeaway", "unit_matchups", "adjusted", "projection", "market", "drivers", "track", "track_text"}
FIT_PARAMS = {"version": 1, "intercept": {"pass": 0.05, "rush": -0.02}, "home": {"pass": 0.01, "rush": 0.0},
              "a": 1.5, "b": 1.0, "resid_sd": 12.5, "win_coef": 0.14, "win_intercept": 0.0,
              "n_pass_pg": 33.0, "n_rush_pg": 25.0, "n_train_games": 120}


def _store_fit(db):
    fit = RatingFit(sport="nfl", kind="ridge_epa", season=2025, week=9,
                    cutoff_utc=datetime(2025, 11, 2, 18, 0, tzinfo=timezone.utc), alpha=25.0,
                    n_plays_pass=9000, n_plays_rush=6000, n_games=120, params_json=FIT_PARAMS)
    db.add(fit)
    db.flush()
    for i, code in enumerate(CODES):
        db.add(RatingValue(fit_id=fit.id, team=code, unit="pass",
                           off_value=0.01 * (i - 15.5), def_value=0.008 * (15.5 - i)))
        db.add(RatingValue(fit_id=fit.id, team=code, unit="rush",
                           off_value=0.005 * (i - 15.5), def_value=0.004 * (15.5 - i)))
    return fit


def _third_down_columns(db):
    """3rd-down counts for every team (usable); no other situational column is filled (unusable)."""
    for row in db.query(NflverseTeamGame).all():
        i = CODES.index(row.team)
        row.t3_att = 60
        row.t3_conv = 15 + i if row.side == "off" else 40 - i


@pytest.fixture
def env(monkeypatch):
    db, client, _ = make_env(monkeypatch, nfl_teams.router, clock_modules=(nfl_players, nfl_teams))
    team_seed(db)
    team_assets(db)
    db.flush()
    _third_down_columns(db)
    db.add(Game(espn_id="9001", sport="nfl", season=2025, state="pre", completed=False,
                away_team_id=ESPN[AWAY], away_team_abbr=AWAY, home_team_id=ESPN[HOME], home_team_abbr=HOME))
    db.add(NflverseGame(game_id=f"2025_09_{AWAY}_{HOME}", season=2025, season_type="REG", week=9,
                        home_team=HOME, away_team=AWAY, espn="9001",
                        kickoff_utc=datetime(2026, 1, 11, 18, 0, tzinfo=timezone.utc)))
    _store_fit(db)
    db.add(GameOddsHistory(game_id="9001", sport="nfl", home_ml_odds=-140, away_ml_odds=120, source="book",
                           content_hash="h1", fetched_at=NOW - timedelta(hours=4)))
    db.commit()
    yield db, client
    db.close()


def _outlook(client):
    r = client.get(URL)
    assert r.status_code == 200
    return r.json()["outlook"]


def _set_track(db, lo, hi, skill=0.004):
    db.query(LabRun).delete()
    db.add(LabRun(kind="backtest", model_key="nfl_gw_matchup_perf", status="done",
                  metrics_json={"skill_vs_market": skill, "skill_ci": [lo, hi], "n_common": 2400,
                                "first_test_season": 2018, "last_test_season": 2025},
                  finished_at=datetime(2026, 1, 5, tzinfo=timezone.utc)))
    db.commit()


# ------------------------------------------------------------------ shape and additivity

def test_new_fields_are_present_and_typed_and_old_fields_remain(env):
    _, client = env
    o = _outlook(client)
    assert OLD_KEYS <= set(o) and NEW_KEYS <= set(o)
    assert len(o["tiles"]) == 4 and len(o["tape"]) == 2 and o["t6"]  # unchanged contract
    assert isinstance(o["takeaway"], str) and o["takeaway"]
    proj = o["projection"]
    assert proj["model_key"] == "nfl_gw_matchup_perf"
    assert proj["margin_lo"] <= proj["margin_home"] <= proj["margin_hi"] and proj["p_lo"] <= proj["p_home"] <= proj["p_hi"]
    assert len(o["drivers"]) == 3 and all(d["text"] and "pts" in d["text"] for d in o["drivers"])
    assert o["adjusted"]["rank_of"] == 32
    units = {u["unit"]: u for u in o["adjusted"]["away"]["units"]}
    assert set(units) == {"pass", "rush"} and units["pass"]["off_raw"] is None  # no plays stored in this test
    assert all(isinstance(m["row"]["label"], str) and m["row"]["format"] for m in o["unit_matchups"])


def test_unit_matchups_are_sorted_by_absolute_gap_and_takeaway_names_the_first(env):
    _, client = env
    o = _outlook(client)
    gaps = [abs(m["gap"]) for m in o["unit_matchups"]]
    assert gaps == sorted(gaps, reverse=True) and len(gaps) == 6  # 2 adjusted units x 2 directions + 3rd down x 2
    first = o["unit_matchups"][0]
    assert first["offense_abbr"] in o["takeaway"] and first["defense_abbr"] in o["takeaway"]
    assert {m["source"] for m in o["unit_matchups"]} == {"adjusted", "situational"}
    for m in o["unit_matchups"]:
        assert m["flag"] in (None, "offense_over_defense", "defense_over_offense")
        if m["flag"] == "offense_over_defense":
            assert m["off_z"] >= 0.5 and m["def_z"] <= -0.5
        if abs(m["gap"]) < EDGE_SD:
            assert m["verdict"]["verdict"] == "even"


def test_situational_pair_with_unusable_data_is_omitted_without_hiding_the_outlook(env):
    _, client = env
    o = _outlook(client)
    labels = " ".join(m["label"] for m in o["unit_matchups"])
    assert "3rd-down conversion" in labels
    for omitted in ("Red-zone TDs", "Explosive plays", "Sacks", "Turnovers"):
        assert omitted not in labels
    assert len(o["tiles"]) == 4 and o["tape"]


def test_hidden_cases_still_return_exactly_null(env):
    db, client = env
    db.add(Game(espn_id="9002", sport="nfl", season=2025, state="post", completed=True,
                away_team_id=ESPN[CODES[1]], home_team_id=ESPN[CODES[2]]))
    db.add(Game(espn_id="9003", sport="nfl", season=2025, state="in", completed=False,
                away_team_id=ESPN[CODES[1]], home_team_id=ESPN[CODES[2]]))
    db.add(Game(espn_id="9004", sport="nfl", season=2026, state="pre", completed=False,
                away_team_id=ESPN[CODES[1]], home_team_id=ESPN[CODES[2]]))
    db.commit()
    for gid in ("9002", "9003", "9004", "424242"):
        r = client.get(f"/analytics/nfl/games/{gid}/outlook")
        assert r.status_code == 200 and r.json() == {"outlook": None}


# ------------------------------------------------------------------ model versus market

def test_response_carries_model_and_market_numbers_and_the_edge(env):
    _, client = env
    o = _outlook(client)
    market, proj = o["market"], o["projection"]
    expected_mkt = no_vig_home(-140, 120)
    assert market["p_home_no_vig"] == pytest.approx(expected_mkt)
    assert (market["ml_home"], market["ml_away"], market["source"]) == (-140, 120, "book")
    assert market["fetched_at"]
    assert market["edge_pp"] == pytest.approx(100 * (proj["p_home"] - expected_mkt))


def test_market_is_null_without_odds_but_the_model_still_shows(env):
    db, client = env
    db.query(GameOddsHistory).delete()
    db.commit()
    o = _outlook(client)
    assert o["market"] is None and o["projection"] is not None


def test_no_fit_stored_nulls_projection_and_drivers_but_tiles_and_tape_render(env):
    db, client = env
    before = db.query(RatingFit).count()
    db.query(RatingFit).delete()
    db.commit()
    o = _outlook(client)
    assert o["projection"] is None and o["drivers"] is None and o["adjusted"] is None
    assert len(o["tiles"]) == 4 and len(o["tape"]) == 2 and o["t6"]
    # situational matchups still lead the page, the adjusted ones are gone
    assert o["unit_matchups"] and {m["source"] for m in o["unit_matchups"]} == {"situational"}
    assert o["market"] is not None
    assert before == 1 and db.query(RatingFit).count() == 0  # the request fitted nothing


def test_request_never_fits_or_writes(env):
    db, client = env
    fits, values = db.query(RatingFit).count(), db.query(RatingValue).count()
    _outlook(client)
    db.rollback()
    assert (db.query(RatingFit).count(), db.query(RatingValue).count()) == (fits, values)
    assert db.query(ProviderJob).count() == 0


# ------------------------------------------------------------------ track text, three states

def test_track_text_without_a_backtest(env):
    _, client = env
    o = _outlook(client)
    assert o["track"] is None and o["track_text"] == "No backtest yet for this model."


def test_track_text_when_the_model_beats_the_market(env):
    db, client = env
    _set_track(db, 0.001, 0.02, skill=0.01)
    o = _outlook(client)
    assert o["track"]["beats_market"] is True
    assert o["track_text"].startswith("Backtested ahead of the market (Brier skill +1.0%")
    assert "95% interval +0.1% to +2.0% over 2,400 games" in o["track_text"]


def test_track_text_when_the_model_does_not_beat_the_market(env):
    db, client = env
    _set_track(db, -0.05, -0.01, skill=-0.03)
    o = _outlook(client)
    assert o["track"]["beats_market"] is False
    assert "does not beat the market" in o["track_text"] and "2,400 games" in o["track_text"]


def test_track_text_when_the_model_cannot_be_told_apart(env):
    db, client = env
    _set_track(db, -0.01, 0.015, skill=0.002)
    o = _outlook(client)
    assert o["track"]["beats_market"] is None
    assert "cannot be told apart from the market" in o["track_text"] and "2,400 games" in o["track_text"]


# ------------------------------------------------------------------ disclosure

def test_payload_has_no_restricted_or_raw_fields(env):
    _, client = env
    body = _outlook(client)
    raw = {"n_blitzers", "ftn_play_id", "n_pass_rushers", "play_id", "is_play_action", "last_error"}
    assert not all_keys(body) & raw
    text = json.dumps(body).lower()
    assert "sportradar" not in text and "closing" not in text
    assert set(body) <= OLD_KEYS | NEW_KEYS
