"""R-06 lab blocks: adjusted vs raw, projection, market and edge, drivers, track record, strength vs weakness.

Everything is read from stored rows on the 4-team mini league. The 2024 week 3 fit is stored with the
real `ensure_fit` (lowered play floor) so the numbers in the blocks are the numbers plan 06 produced.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from src.lab import outlook
from src.lab.baselines.market import no_vig_home
from src.lab.outlook import build_lab_outlook, strength_vs_weakness
from src.lab.ratings import store
from src.models import GameOdds, GameOddsHistory, LabRun
from tests.lab._league import DEF_PASS_EPA, OFF_PASS_EPA, seed_league

ESPN_ID = "42024031"          # 2024 week 3, AAA at DDD (unplayed)
CODES = {"away": "AAA", "home": "DDD"}
NOW = datetime(2024, 9, 20, 12, 0)   # naive UTC, two days before the week 3 kickoff
MIN_PLAYS = 100


@pytest.fixture
def league(lab_db):
    seed_league(lab_db)
    return lab_db


@pytest.fixture
def fitted(league):
    fit_id = store.ensure_fit(league, 2024, 3, alpha=1.0, min_plays=MIN_PLAYS)
    assert fit_id is not None
    return league, store.load_fit(league, fit_id)


def _team(block, side):
    return {u["unit"]: u for u in block[side]["units"]}


# ------------------------------------------------------------------ adjusted vs raw

def test_adjusted_is_intercept_plus_coefficient_and_defense_rank_is_ascending(fitted):
    db, fit = fitted
    blocks = build_lab_outlook(db, ESPN_ID, CODES, now=NOW)
    adjusted = blocks["adjusted"]
    away = _team(adjusted, "away")  # AAA
    home = _team(adjusted, "home")  # DDD
    for unit in ("pass", "rush"):
        assert away[unit]["off_adjusted"] == pytest.approx(fit.intercept[unit] + fit.off[unit]["AAA"])
        assert away[unit]["def_adjusted"] == pytest.approx(fit.intercept[unit] + fit.defense[unit]["AAA"])
        assert home[unit]["off_adjusted"] == pytest.approx(fit.intercept[unit] + fit.off[unit]["DDD"])
    # AAA has the best seeded defense (lowest EPA allowed) and the best offense; DDD is the worst of both.
    assert away["pass"]["def_rank"] == 1 and home["pass"]["def_rank"] == 4
    assert away["pass"]["off_rank"] == 1 and home["pass"]["off_rank"] == 4
    assert adjusted["rank_of"] == 4 and adjusted["away"]["abbr"] == "AAA"


def test_raw_value_matches_a_hand_average_of_games_before_the_cutoff(fitted):
    db, _ = fitted
    adjusted = build_lab_outlook(db, ESPN_ID, CODES, now=NOW)["adjusted"]
    aaa = _team(adjusted, "away")["pass"]
    # 2024 weeks 1 and 2 only: AAA faced BBB then CCC, 40 pass plays each.
    expected_off = ((OFF_PASS_EPA["AAA"] + DEF_PASS_EPA["BBB"]) + (OFF_PASS_EPA["AAA"] + DEF_PASS_EPA["CCC"])) / 2
    expected_def = ((OFF_PASS_EPA["BBB"] + DEF_PASS_EPA["AAA"]) + (OFF_PASS_EPA["CCC"] + DEF_PASS_EPA["AAA"])) / 2
    assert aaa["off_raw"] == pytest.approx(expected_off) and aaa["off_n"] == 80
    assert aaa["def_raw"] == pytest.approx(expected_def) and aaa["def_n"] == 80


def test_matchups_cover_both_directions_and_units_with_oriented_z(fitted):
    db, _ = fitted
    rows = build_lab_outlook(db, ESPN_ID, CODES, now=NOW)["adjusted_matchups"]
    assert len(rows) == 4
    assert {(r["offense_side"], r["unit"]) for r in rows} == {
        ("away", "pass"), ("away", "rush"), ("home", "pass"), ("home", "rush")}
    by = {(r["offense_side"], r["unit"]): r for r in rows}
    strong_off = by[("away", "pass")]   # AAA offense (best) vs DDD defense (worst)
    assert strong_off["off_z"] > 0 > strong_off["def_z"]
    assert strong_off["gap"] == pytest.approx(strong_off["off_z"] - strong_off["def_z"])
    assert strong_off["verdict"]["side"] == "offense" and strong_off["flag"] == "offense_over_defense"
    weak_off = by[("home", "pass")]     # DDD offense (worst) vs AAA defense (best)
    assert weak_off["off_z"] < 0 < weak_off["def_z"]
    assert weak_off["verdict"]["side"] == "defense" and weak_off["flag"] == "defense_over_offense"


# ------------------------------------------------------------------ projection and drivers

def test_projection_fields_are_ordered_and_margin_is_renamed_once(fitted):
    db, _ = fitted
    proj = build_lab_outlook(db, ESPN_ID, CODES, now=NOW)["projection"]
    assert "margin_hat" not in proj
    assert proj["margin_lo"] <= proj["margin_home"] <= proj["margin_hi"]
    assert proj["p_lo"] <= proj["p_home"] <= proj["p_hi"]
    assert proj["model_key"] == "nfl_gw_matchup_perf" and proj["n_train_games"] > 0
    assert proj["fit_cutoff"].startswith("2024-09-22")
    # AAA (away) is far stronger than DDD: the home margin is negative and the home win chance below half.
    assert proj["margin_home"] < 0 and proj["p_home"] < 0.5


def test_drivers_are_the_three_largest_terms_in_points(fitted):
    db, fit = fitted
    from src.lab.ratings.ridge_unit import project_game
    full = project_game(fit, "DDD", "AAA")
    drivers = build_lab_outlook(db, ESPN_ID, CODES, now=NOW)["drivers"]
    assert len(drivers) == 3
    expected = sorted(full["contributions"], key=lambda t: -abs(t["points"]))[:3]
    assert [d["key"] for d in drivers] == [t["key"] for t in expected]
    assert [abs(d["points"]) for d in drivers] == sorted((abs(d["points"]) for d in drivers), reverse=True)
    for d in drivers:
        assert d["text"] is None  # filled later by takeaways.driver_text
        owner = CODES["away"] if d["key"].startswith("away_") else CODES["home"]
        assert d["team_abbr"] == owner and d["opp_abbr"] != owner
        sign = -1 if d["key"].startswith("away_") else 1
        assert d["team_points"] == pytest.approx(sign * d["points"])


# ------------------------------------------------------------------ market and edge

def _history(db, home_ml, away_ml, fetched_at, source="book", game_id=ESPN_ID):
    db.add(GameOddsHistory(game_id=game_id, sport="nfl", home_ml_odds=home_ml, away_ml_odds=away_ml,
                           source=source, content_hash=f"{home_ml}{away_ml}{fetched_at:%H%M%S%d}",
                           fetched_at=fetched_at))
    db.commit()


def test_edge_is_model_minus_market_in_percentage_points(league):
    _history(league, -110, -110, NOW - timedelta(hours=3))
    market = outlook._market_block(league, ESPN_ID, NOW, 0.60)
    assert market["p_home_no_vig"] == pytest.approx(0.5)
    assert market["edge_pp"] == pytest.approx(10.0)
    assert market["ml_home"] == -110 and market["source"] == "book" and market["fetched_at"]
    assert outlook._market_block(league, ESPN_ID, NOW, 0.40)["edge_pp"] == pytest.approx(-10.0)
    # an uneven pair: the edge is exactly 100 * (model - no-vig market)
    _history(league, -150, 130, NOW - timedelta(hours=1))
    uneven = outlook._market_block(league, ESPN_ID, NOW, 0.60)
    assert uneven["edge_pp"] == pytest.approx(100 * (0.60 - no_vig_home(-150, 130)))


def test_market_prefers_newest_history_at_or_before_now_and_skips_future_rows(league):
    _history(league, -110, -110, NOW - timedelta(days=1))
    _history(league, -200, 170, NOW - timedelta(hours=2))
    _history(league, 300, -400, NOW + timedelta(hours=5))   # not knowable yet
    market = outlook._market_block(league, ESPN_ID, NOW, None)
    assert market["ml_home"] == -200 and market["edge_pp"] is None


def test_market_falls_back_to_current_odds_row_and_is_none_without_odds(league):
    assert outlook._market_block(league, ESPN_ID, NOW, 0.6) is None
    league.add(GameOdds(game_id=ESPN_ID, sport="nfl", home_ml_odds=-130, away_ml_odds=110,
                        source="espn", fetched_at=NOW - timedelta(hours=1)))
    league.commit()
    market = outlook._market_block(league, ESPN_ID, NOW, 0.6)
    assert market["ml_home"] == -130 and market["source"] == "espn"
    # a history row with a missing price is skipped, not used as a made-up number
    _history(league, None, 110, NOW - timedelta(minutes=30))
    assert outlook._market_block(league, ESPN_ID, NOW, 0.6)["ml_home"] == -130


# ------------------------------------------------------------------ track record

def _run(db, *, lo, hi, skill=0.01, status="done", model="nfl_gw_matchup_perf", finished=None, n=500):
    run = LabRun(kind="backtest", model_key=model, status=status,
                 metrics_json={"skill_vs_market": skill, "skill_ci": None if lo is None else [lo, hi],
                               "n_common": n, "first_test_season": 2018, "last_test_season": 2025},
                 finished_at=finished or datetime(2026, 11, 1, tzinfo=timezone.utc))
    db.add(run)
    db.commit()
    return run


@pytest.mark.parametrize("lo, hi, expected", [
    (0.001, 0.03, True),       # whole interval above zero
    (-0.04, -0.002, False),    # whole interval below zero
    (-0.01, 0.02, None),       # straddles zero
    (None, None, None),        # no interval stored
])
def test_track_beats_market_truth_table(league, lo, hi, expected):
    run = _run(league, lo=lo, hi=hi)
    track = outlook._track_block(league)
    assert track["beats_market"] is expected
    assert track["run_id"] == run.id and track["n"] == 500
    assert (track["first_season"], track["last_season"]) == (2018, 2025)
    assert track["ci_lo"] == lo and track["ci_hi"] == hi


def test_track_uses_latest_done_run_of_the_model_only(league):
    _run(league, lo=-0.01, hi=0.01, finished=datetime(2026, 10, 1, tzinfo=timezone.utc))
    newest = _run(league, lo=0.01, hi=0.02, finished=datetime(2026, 11, 5, tzinfo=timezone.utc))
    _run(league, lo=-0.5, hi=-0.4, status="failed", finished=datetime(2026, 11, 9, tzinfo=timezone.utc))
    _run(league, lo=-0.5, hi=-0.4, model="nfl_gw_logit_perf", finished=datetime(2026, 11, 9, tzinfo=timezone.utc))
    assert outlook._track_block(league)["run_id"] == newest.id


def test_track_is_none_without_a_run(league):
    assert league.scalars(select(LabRun)).first() is None
    assert outlook._track_block(league) is None
    assert build_lab_outlook(league, ESPN_ID, CODES, now=NOW)["track"] is None


# ------------------------------------------------------------------ degradation and guards

def test_every_block_is_none_not_an_exception_when_nothing_is_stored(league):
    blocks = build_lab_outlook(league, ESPN_ID, CODES, now=NOW)   # league seeded, no fit, no odds, no run
    assert set(blocks) == {"adjusted", "adjusted_matchups", "projection", "market", "drivers", "track"}
    assert all(v is None for v in blocks.values())
    unknown = build_lab_outlook(league, "no-such-game", CODES, now=NOW)
    assert all(v is None for v in unknown.values())


def test_market_and_track_survive_a_missing_fit(league):
    _history(league, -110, -110, NOW - timedelta(hours=1))
    _run(league, lo=-0.01, hi=0.01)
    blocks = build_lab_outlook(league, ESPN_ID, CODES, now=NOW)
    assert blocks["projection"] is None and blocks["drivers"] is None and blocks["adjusted"] is None
    assert blocks["market"]["edge_pp"] is None and blocks["market"]["p_home_no_vig"] == pytest.approx(0.5)
    assert blocks["track"]["beats_market"] is None


@pytest.mark.parametrize("off_z, def_z, expected", [
    (0.5, -0.5, "offense_over_defense"),
    (1.2, -0.9, "offense_over_defense"),
    (-0.5, 0.5, "defense_over_offense"),
    (-1.0, 2.0, "defense_over_offense"),
    (0.49, -0.5, None),        # just under the threshold on one side
    (0.5, -0.49, None),
    (0.8, 0.8, None),          # strong meets strong
    (-0.8, -0.8, None),        # weak meets weak
    (0.0, 0.0, None),
])
def test_strength_vs_weakness_truth_table(off_z, def_z, expected):
    assert strength_vs_weakness(off_z, def_z) == expected


# ------------------------------------------------------------------ projected total and market total (15.1-15)

TOTAL_MODEL = {"intercept": 21.0, "home": 1.0, "off": {"AAA": 3.0, "DDD": -2.0},
               "def": {"AAA": -1.0, "DDD": 2.0}, "resid_sd_total": 9.0}


def _store_total(db, fit_id, model):
    from src.models import RatingFit
    row = db.get(RatingFit, fit_id)
    row.params_json = {**row.params_json, "total_points": model}
    db.commit()


def test_projection_total_fields_come_from_the_stored_model(league):
    fit_id = store.ensure_fit(league, 2024, 3, alpha=1.0, min_plays=MIN_PLAYS)
    # the mini league has too few games for a points model: the key is stored as null, fields are null
    proj = build_lab_outlook(league, ESPN_ID, CODES, now=NOW)["projection"]
    assert proj["total_pts"] is None and proj["home_pts"] is None and proj["total_hi"] is None
    _store_total(league, fit_id, TOTAL_MODEL)
    proj = build_lab_outlook(league, ESPN_ID, CODES, now=NOW)["projection"]   # DDD home, AAA away
    assert proj["home_pts"] == pytest.approx(21 + 1 + -2 + -1)
    assert proj["away_pts"] == pytest.approx(21 + 3 + 2)
    assert proj["total_pts"] == pytest.approx(proj["home_pts"] + proj["away_pts"])
    from src.lab.ratings.points_total import Z_80
    assert proj["total_lo"] == pytest.approx(proj["total_pts"] - Z_80 * 9)
    assert proj["total_hi"] == pytest.approx(proj["total_pts"] + Z_80 * 9)


def test_fit_without_total_points_key_is_refit_by_ensure(league):
    from src.models import RatingFit
    fit_id = store.ensure_fit(league, 2024, 3, alpha=1.0, min_plays=MIN_PLAYS)
    row = league.get(RatingFit, fit_id)
    params = dict(row.params_json)
    params.pop("total_points")
    row.params_json = params
    league.commit()
    assert store.load_total_model(league, fit_id) is None
    new_id = store.ensure_fit(league, 2024, 3, alpha=1.0, min_plays=MIN_PLAYS)
    assert "total_points" in league.get(RatingFit, new_id).params_json
    # a fit that carries the key (even null) is current and is not refit again
    assert store.ensure_fit(league, 2024, 3, alpha=1.0, min_plays=MIN_PLAYS) == new_id


def test_market_block_carries_total_line_from_game_odds(league):
    league.add(GameOdds(game_id=ESPN_ID, sport="nfl", home_ml_odds=-130, away_ml_odds=110, total=44.5,
                        source="espn", fetched_at=NOW - timedelta(hours=1)))
    league.commit()
    assert outlook._market_block(league, ESPN_ID, NOW, 0.6)["total_line"] == 44.5
    _history(league, -110, -110, NOW - timedelta(hours=3))
    assert outlook._market_block(league, ESPN_ID, NOW, 0.6)["total_line"] == 44.5


def test_market_total_line_is_none_without_a_total(league):
    _history(league, -110, -110, NOW - timedelta(hours=3))
    assert outlook._market_block(league, ESPN_ID, NOW, 0.6)["total_line"] is None


def test_market_total_line_is_returned_without_a_moneyline_pair(league):
    """SRV-WR-04: a stored total is sent even when no moneyline pair exists; prices and edge are then None."""
    league.add(GameOdds(game_id=ESPN_ID, sport="nfl", home_ml_odds=None, away_ml_odds=None, total=47.5,
                        source="espn", fetched_at=NOW - timedelta(hours=1)))
    league.commit()
    market = outlook._market_block(league, ESPN_ID, NOW, 0.6)
    assert market == {"p_home_no_vig": None, "ml_home": None, "ml_away": None, "source": None, "fetched_at": None,
                      "edge_pp": None, "total_line": 47.5}
    from src.api.nfl_schemas import Market
    assert Market(**market).p_home_no_vig is None


def test_market_total_line_is_never_read_from_after_now(league):
    """SRV-WR-04: the total obeys the same fetched_at <= now bound as the moneyline candidates."""
    league.add(GameOdds(game_id=ESPN_ID, sport="nfl", home_ml_odds=-130, away_ml_odds=110, total=51.0,
                        source="espn", fetched_at=NOW + timedelta(hours=2)))       # not knowable at NOW
    league.add(GameOddsHistory(game_id=ESPN_ID, sport="nfl", home_ml_odds=-110, away_ml_odds=-110, total=43.0,
                               source="book", content_hash="past-total", fetched_at=NOW - timedelta(hours=3)))
    league.add(GameOddsHistory(game_id=ESPN_ID, sport="nfl", home_ml_odds=-110, away_ml_odds=-110, total=52.0,
                               source="book", content_hash="future-total", fetched_at=NOW + timedelta(hours=2)))
    league.commit()
    assert outlook._market_block(league, ESPN_ID, NOW, 0.6)["total_line"] == 43.0
