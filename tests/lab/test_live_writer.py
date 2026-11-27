"""The live writer: one insert-only row per (frozen version, game), written between T-60 and T-20 (decision 1 = B).

The seed league's unplayed 2024 week 3 is the playground: two games kicking off at the same instant K. The
writer's clock is the `now` argument, so every timing rule is tested with exact minutes.
"""
import math
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from src.lab import live, predict
from src.lab.baselines.market import no_vig_home
from src.lab.defaults import DEFAULT_MODELS
from src.lab.pregame.build import build_pregame_features
from src.lab.ratings.margin_win import win_prob
from tests.lab._live_helpers import (E1, E2, G1, G2, HOME_ML, MIN_TRAIN, WEEK3 as K, current_odds, history_odds,
                                     live_rows, make_version, minutes_before, prepare_league)

MATCHUP = "nfl_gw_matchup_perf"
LOGIT = "nfl_gw_logit_perf"
BLEND = "nfl_gw_blended"
P_FRESH = no_vig_home(HOME_ML, 130)


@pytest.fixture
def world(lab_db):
    prepare_league(lab_db)
    return lab_db


def run(db, now, *, elapsed_clock=lambda: 0.0, **kw):
    return live.write_live_predictions(db, now, min_train_rows=MIN_TRAIN, elapsed_clock=elapsed_clock, **kw)


def at(minutes):
    """The instant `minutes` before kickoff."""
    return minutes_before(K, minutes)


def fresh_odds(db, *espn_ids, minutes_before_kickoff=70):
    for espn in espn_ids:
        history_odds(db, espn, at(minutes_before_kickoff))


# ----------------------------------------------------------------------- window and idempotence

def test_writes_exactly_one_row_per_version_and_game_inside_the_window(world):
    v1, v2 = make_version(world, MATCHUP), make_version(world, LOGIT)
    fresh_odds(world, E1, E2)
    assert run(world, at(61))["due"] == 0 and live_rows(world) == []          # none before T-60
    counts = run(world, at(59))
    assert counts["due"] == 4 and counts["written"] == 4, counts
    rows = live_rows(world)
    assert sorted((r["model_version_id"], r["game_id"]) for r in rows) == sorted(
        (v, g) for v in (v1, v2) for g in (G1, G2))
    again = run(world, at(58))                                                  # idempotent second run
    assert again["due"] == 0 and again["written"] == 0
    assert [r["id"] for r in live_rows(world)] == [r["id"] for r in rows]


def test_a_game_is_never_written_at_or_after_kickoff(world):
    make_version(world, MATCHUP)
    fresh_odds(world, E1, E2)
    for now in (K, K + timedelta(minutes=10)):
        counts = run(world, now)
        assert counts["written"] == 0 and counts["skipped_started"] == 2
    assert live_rows(world) == []
    last = run(world, K - timedelta(seconds=1))                                  # still before kickoff: written
    assert last["written"] == 2


def test_never_at_or_after_kickoff_even_at_the_cutoff_with_no_odds(world):
    """(F) the cutoff rule writes with nothing at T-20, but never once the game has started."""
    make_version(world, MATCHUP)
    assert run(world, K)["written"] == 0
    assert run(world, K + timedelta(minutes=1))["written"] == 0
    assert live_rows(world) == []


def test_predictions_are_discarded_if_computation_reaches_kickoff(world):
    make_version(world, MATCHUP)
    fresh_odds(world, E1, E2)
    clock = iter([0.0, 2.0]).__next__
    counts = run(world, K - timedelta(seconds=1), elapsed_clock=clock)
    assert counts["due"] == counts["skipped_started"] == 2
    assert counts["written"] == 0
    assert live_rows(world) == []


# ----------------------------------------------------------------------- as_of and the shared path

def _values_from_build(db, key, game_id):
    model = DEFAULT_MODELS[key]
    feats, _ = build_pregame_features(db, game_ids=[game_id], feature_keys=model.feature_keys,
                                      lead_minutes=60, fit_missing=False)
    return {k: (None if math.isnan(float(feats.at[game_id, k])) else float(feats.at[game_id, k]))
            for k in model.feature_keys}


def _same(a: dict, b: dict):
    assert a.keys() == b.keys()
    for k in a:
        if a[k] is None or b[k] is None:
            assert a[k] is None and b[k] is None, k
        else:
            assert a[k] == pytest.approx(b[k], abs=1e-9), k


def test_features_json_is_built_at_kickoff_minus_60_whatever_the_write_time(world):
    v1 = make_version(world, LOGIT, 1)
    fresh_odds(world, E1, E2)
    run(world, at(55))                                    # written at T-55 with a fresh price
    v2 = make_version(world, LOGIT, 2)
    run(world, at(15))                                    # a second version written at the T-20 cutoff
    early = [r for r in live_rows(world, v1) if r["game_id"] == G1][0]
    late = [r for r in live_rows(world, v2) if r["game_id"] == G1][0]
    for row in (early, late):
        assert row["features_json"]["as_of"] == (K - timedelta(minutes=60)).isoformat()
        assert row["features_json"]["lead_minutes"] == 60
    assert early["features_json"]["values"] == late["features_json"]["values"]   # identical features
    _same(early["features_json"]["values"], _values_from_build(world, LOGIT, G1))
    assert early["created_at"] == at(55) and late["created_at"] == at(15)
    for row in (early, late):
        assert row["features_json"]["as_of"] <= row["created_at"].isoformat() < K.isoformat()


def test_pipeline_row_stores_a_fit_that_reproduces_its_probability(world):
    make_version(world, LOGIT)
    fresh_odds(world, E1, E2)
    run(world, at(55))
    row = live_rows(world)[0]
    fit = row["fit_json"]
    assert fit["features"] == list(DEFAULT_MODELS[LOGIT].feature_keys) and fit["n_train"] >= MIN_TRAIN
    assert predict.predict_from_fit_json(fit, row["features_json"]["values"]) == pytest.approx(row["p_home"], abs=1e-9)
    assert row["pred_margin"] is None


def test_matchup_row_uses_the_stored_weekly_fit(world):
    from sqlalchemy import select
    from src.lab.ratings import store
    from src.models import RatingFit
    make_version(world, MATCHUP)
    fresh_odds(world, E1, E2)
    run(world, at(55))
    row = [r for r in live_rows(world) if r["game_id"] == G1][0]
    fit_id = world.execute(select(RatingFit.id).where(RatingFit.season == 2024, RatingFit.week == 3)).scalar_one()
    p, margin, _ = predict.predict_matchup(store.load_fit(world, fit_id), "DDD", "AAA")
    assert row["p_home"] == pytest.approx(p) and row["pred_margin"] == pytest.approx(margin)
    evidence = row["fit_json"]
    assert evidence["season"] == 2024 and evidence["week"] == 3
    saved_margin = evidence["intercept_points"] + sum(term["points"] for term in evidence["contributions"])
    assert saved_margin == pytest.approx(row["pred_margin"])
    assert win_prob(evidence["win_map"], saved_margin) == pytest.approx(row["p_home"])


def test_poisoning_after_the_write_cannot_change_features_or_the_row(world):
    make_version(world, LOGIT)
    fresh_odds(world, E1, E2)
    run(world, at(55))
    before = [dict(r) for r in live_rows(world)]
    # scramble the results and plays of this week and of the finished week before it, after the write time
    world.execute(text("UPDATE nflverse_games SET home_score = 99, away_score = 0 WHERE season = 2024 AND week = 3"))
    world.execute(text("UPDATE nflverse_team_game SET sum_epa = sum_epa * 50 WHERE season = 2024 AND week = 3"))
    world.execute(text("UPDATE nflverse_plays SET epa = -epa * 9 WHERE season = 2024 AND week = 3"))
    world.commit()
    # features rebuilt now at the same as_of match what the row stored: the writer only saw knowable data
    _same(before[0]["features_json"]["values"], _values_from_build(world, LOGIT, before[0]["game_id"]))
    assert [dict(r) for r in live_rows(world)] == before
    for statement in ("UPDATE live_predictions SET p_home = 0.5", "DELETE FROM live_predictions"):
        with pytest.raises(DBAPIError, match="append-only"):
            with world.begin_nested():
                world.execute(text(statement))


# ----------------------------------------------------------------------- missing fit (decision 6)

def test_missing_stored_fit_is_skipped_counted_and_writes_no_row(lab_db):
    from tests.lab._league import seed_league
    seed_league(lab_db)                                    # no rating fits stored
    make_version(lab_db, MATCHUP)
    fresh_odds(lab_db, E1, E2)
    counts = run(lab_db, at(55))
    assert counts["skipped_no_fit"] == 2 and counts["written"] == 0 and counts["due"] == 2
    assert live_rows(lab_db) == []


@pytest.mark.parametrize("column, stale_value", [("alpha", 1.0), ("cutoff_utc", K - timedelta(days=3))])
def test_a_stale_stored_fit_is_skipped_for_every_rating_model_then_written_once_current(world, column, stale_value):
    """A fit built with another alpha or cutoff writes nothing (rows are insert-only, so no stale numbers, and
    no imputed constant standing in for the missing matchup feature); the next tick writes once it is current."""
    versions = [make_version(world, key) for key in (MATCHUP, LOGIT, BLEND)]
    fresh_odds(world, E1, E2)
    history_odds(world, E1, at(5 * 60))
    history_odds(world, E2, at(5 * 60))
    good = world.execute(text(f"SELECT {column} FROM rating_fits WHERE season = 2024 AND week = 3")).scalar_one()
    world.execute(text(f"UPDATE rating_fits SET {column} = :v WHERE season = 2024 AND week = 3"), {"v": stale_value})
    world.commit()
    counts = run(world, at(55))
    assert counts["due"] == 6 and counts["skipped_no_fit"] == 6 and counts["written"] == 0, counts
    assert live_rows(world) == []
    world.execute(text(f"UPDATE rating_fits SET {column} = :v WHERE season = 2024 AND week = 3"), {"v": good})
    world.commit()
    counts = run(world, at(54))
    assert counts["skipped_no_fit"] == 0 and counts["written"] >= 4, counts
    assert {r["model_version_id"] for r in live_rows(world)} >= set(versions[:2])


# ----------------------------------------------------------------------- blended variant

def test_blended_skips_games_without_an_opening_line(world):
    vid = make_version(world, BLEND)
    history_odds(world, E1, at(5 * 60))                    # the opening line (before as_of)
    history_odds(world, E1, at(70))                        # a fresh price
    history_odds(world, E2, at(58))                        # fresh, but fetched AFTER as_of: no opening line
    counts = run(world, at(55))
    assert counts["written"] == 1 and counts["skipped_no_open_line"] == 1
    rows = live_rows(world, vid)
    assert [r["game_id"] for r in rows] == [G1]
    fit = rows[0]["fit_json"]
    assert fit["beta"] == 0.25 and fit["beta_source"] == "prior" and fit["n_beta_rows"] == 0
    assert rows[0]["p_home"] == pytest.approx(predict.predict_blend(fit["p_matchup"], fit["p_open"], 0.25))
    assert rows[0]["pred_margin"] is None


def test_fit_beta_is_a_pure_grid_search_over_zero_to_one():
    assert predict.BETA_GRID[0] == 0.0 and predict.BETA_GRID[-1] == 1.0 and len(predict.BETA_GRID) == 21
    # the matchup probability always knows the winner and the opening line is a coin flip: beta goes to 1
    rows = [(1, 0.8, 0.5), (0, 0.2, 0.5)] * 20
    assert predict.fit_beta(rows) == 1.0
    # the opening line is right and the matchup model is anti-correlated: beta goes to 0
    assert predict.fit_beta([(1, 0.2, 0.8), (0, 0.8, 0.2)] * 20) == 0.0
    assert predict.predict_blend(0.9, 0.5, 0.0) == pytest.approx(0.5)
    assert predict.predict_blend(0.9, 0.5, 1.0) == pytest.approx(0.9)


def test_blended_uses_the_prior_below_150_graded_rows_and_a_refit_above(world):
    vid = make_version(world, BLEND)
    history_odds(world, E1, at(5 * 60))
    history_odds(world, E1, at(70))

    def seed(n, prefix):
        from tests.lab._live_helpers import insert_grade, insert_prediction
        for i in range(n):
            y = i % 2
            pm, po = (0.8 if y == 1 else 0.2), 0.5
            pid = insert_prediction(world, vid, f"{prefix}_{i:04d}", 0.6, fit_json={"p_matchup": pm, "p_open": po})
            insert_grade(world, pid, y, 0.6)
        world.commit()

    seed(149, "A")
    run(world, at(55))
    assert live_rows(world, vid)[-1]["fit_json"]["beta_source"] == "prior"
    # a second version of the blend sees only its own graded rows: give it 150 helpful ones
    vid2 = make_version(world, BLEND, 2)
    from tests.lab._live_helpers import insert_grade, insert_prediction
    for i in range(150):
        y = i % 2
        pid = insert_prediction(world, vid2, f"B_{i:04d}", 0.6, fit_json={"p_matchup": 0.8 if y else 0.2, "p_open": 0.5})
        insert_grade(world, pid, y, 0.6)
    world.commit()
    run(world, at(54))
    fit = [r for r in live_rows(world, vid2) if r["game_id"] == G1][0]["fit_json"]
    assert fit["beta_source"] == "refit" and fit["n_beta_rows"] == 150
    assert fit["beta"] == predict.fit_beta([(i % 2, 0.8 if i % 2 else 0.2, 0.5) for i in range(150)]) == 1.0


# ----------------------------------------------------------------------- the market price rule

def test_market_prob_is_the_newest_observation_at_or_before_the_write_time(world):
    v1 = make_version(world, MATCHUP, 1)
    history_odds(world, E1, at(70), -150, 130)
    history_odds(world, E1, at(40), -300, 250)              # fetched AFTER the first write time
    run(world, at(55))
    row = live_rows(world, v1)[0]
    assert row["game_id"] == G1 and row["market_prob"] == pytest.approx(no_vig_home(-150, 130))
    v2 = make_version(world, MATCHUP, 2)
    run(world, at(30))                                       # now the second price is the newest at or before now
    row2 = [r for r in live_rows(world, v2) if r["game_id"] == G1][0]
    assert row2["market_prob"] == pytest.approx(no_vig_home(-300, 250))
    assert row2["market_fetched_at"] == at(40)
    assert row["market_fetched_at"] == at(70)               # the first row never saw the later price


# ----------------------------------------------------------------------- decision 1 acceptance tests

def test_decision1_A_fresh_odds_give_one_row_at_once(world):
    vid = make_version(world, MATCHUP)
    history_odds(world, E1, at(70))
    history_odds(world, E2, at(70))
    counts = run(world, at(55))
    assert counts["written"] == 2 and counts["written_at_cutoff"] == 0 and counts["deferred_waiting_odds"] == 0
    row = [r for r in live_rows(world, vid) if r["game_id"] == G1][0]
    assert row["market_prob"] == pytest.approx(P_FRESH)
    assert row["market_fetched_at"] == at(70) and row["created_at"] == at(55)
    assert row["market_source"] == "test"


def test_decision1_B_odds_arrive_late_the_writer_waits_then_writes_with_that_price(world):
    vid = make_version(world, MATCHUP)
    history_odds(world, E1, at(5 * 60))                     # stale only
    history_odds(world, E2, at(70))                         # fresh
    counts = run(world, at(55))
    assert counts["written"] == 1 and counts["deferred_waiting_odds"] == 1
    assert [r["game_id"] for r in live_rows(world, vid)] == [G2]
    counts = run(world, at(35))
    assert counts["written"] == 0 and counts["deferred_waiting_odds"] == 1      # still waiting: no row
    history_odds(world, E1, at(32), -200, 170)
    counts = run(world, at(30))
    assert counts["written"] == 1 and counts["written_at_cutoff"] == 0
    row = [r for r in live_rows(world, vid) if r["game_id"] == G1][0]
    assert row["market_prob"] == pytest.approx(no_vig_home(-200, 170)) and row["market_fetched_at"] == at(32)


def test_decision1_C_cutoff_with_no_odds_writes_null_market_fields(world):
    vid = make_version(world, MATCHUP)
    counts = run(world, at(25))
    assert counts["written"] == 0 and counts["deferred_waiting_odds"] == 2 and live_rows(world) == []
    counts = run(world, at(15))
    assert counts["written"] == 2 and counts["written_at_cutoff"] == 2
    for row in live_rows(world, vid):
        assert row["market_prob"] is None and row["market_source"] is None and row["market_fetched_at"] is None


def test_decision1_C2_cutoff_with_only_a_stale_price_keeps_its_age_visible(world):
    vid = make_version(world, MATCHUP)
    history_odds(world, E1, at(5 * 60))
    run(world, at(25))
    assert live_rows(world, vid) == []
    counts = run(world, at(15))
    assert counts["written_at_cutoff"] == 2
    row = [r for r in live_rows(world, vid) if r["game_id"] == G1][0]
    assert row["market_prob"] is not None and row["market_fetched_at"] == at(5 * 60)
    assert row["market_fetched_at"] < K - timedelta(minutes=90)


def test_decision1_D_an_unchanged_line_is_fresh_through_the_current_row(world):
    """History dedupes an unchanged line, but game_odds.fetched_at advances on every fetch."""
    vid = make_version(world, MATCHUP)
    history_odds(world, E1, at(5 * 60), -110, -110)         # the one old history row
    current_odds(world, E1, at(65), -200, 170)              # the current row, fetched at T-65
    assert run(world, at(61))["due"] == 0
    counts = run(world, at(59))                              # the first tick after T-60
    assert counts["written"] == 1 and counts["deferred_waiting_odds"] == 1   # G2 has no odds at all
    row = live_rows(world, vid)[0]
    assert row["game_id"] == G1 and row["market_prob"] == pytest.approx(no_vig_home(-200, 170))
    assert row["market_fetched_at"] == at(65) and row["market_source"] == "test_current"


def test_decision1_E_naive_utc_timestamps_compare_with_an_aware_now(world):
    """fetched_at is stored naive; exactly kickoff - 90 minutes is fresh, one minute older is not."""
    vid = make_version(world, MATCHUP)
    history_odds(world, E1, at(90))
    history_odds(world, E2, at(91))
    counts = run(world, at(55))                              # no TypeError from naive vs aware
    assert counts["written"] == 1 and counts["deferred_waiting_odds"] == 1
    assert [r["game_id"] for r in live_rows(world, vid)] == [G1]


def test_a_price_fetched_after_now_is_never_used(world):
    vid = make_version(world, MATCHUP)
    history_odds(world, E1, at(40))                          # fetched 15 minutes after the tick below
    counts = run(world, at(55))
    assert counts["written"] == 0 and live_rows(world, vid) == []


# ----------------------------------------------------------------------- X-1 session discipline

def test_x1_no_transaction_is_open_when_features_are_built_or_a_pipeline_is_fit(world, monkeypatch):
    make_version(world, LOGIT)
    fresh_odds(world, E1, E2)
    seen = []
    real_build, real_fit = live.build_pregame_features, predict.fit_predict_pipeline

    def spy_build(*a, **kw):
        seen.append(("build", world.in_transaction()))
        return real_build(*a, **kw)

    def spy_fit(*a, **kw):
        seen.append(("fit", world.in_transaction()))
        return real_fit(*a, **kw)

    monkeypatch.setattr(live, "build_pregame_features", spy_build)
    monkeypatch.setattr(predict, "fit_predict_pipeline", spy_fit)
    counts = run(world, at(55))
    assert counts["written"] == 2
    assert ("build", False) in seen and ("fit", False) in seen
    assert all(not in_tx for _, in_tx in seen)
    assert not world.in_transaction()                         # nothing is left open when the writer returns


def test_the_async_wrapper_opens_and_closes_its_own_session(world):
    import asyncio
    from sqlalchemy.orm import sessionmaker
    make_version(world, MATCHUP)
    fresh_odds(world, E1, E2)
    factory = sessionmaker(bind=world.get_bind(), expire_on_commit=False)
    opened = []

    def tracking_factory():
        s = factory()
        opened.append(s)
        return s

    counts = asyncio.run(live.run_live_writer(tracking_factory, at(55)))
    assert counts["written"] == 2 and len(opened) == 1
    assert not opened[0].in_transaction()
    world.expire_all()
    assert len(live_rows(world)) == 2


def test_a_version_whose_recipe_changed_is_skipped_not_written_under_the_old_label(world):
    make_version(world, MATCHUP, spec_hash="0" * 64)
    fresh_odds(world, E1, E2)
    counts = run(world, at(55))
    assert counts["skipped_spec_mismatch"] == 1 and counts["written"] == 0 and live_rows(world) == []


def test_a_lead_longer_than_the_backtest_lead_is_refused(world):
    make_version(world, MATCHUP)
    with pytest.raises(ValueError):
        live.write_live_predictions(world, at(55), lead_minutes=90)   # as_of would fall after the write time


def test_writer_then_grader_make_one_prediction_one_grade_and_leave_user_picks_alone(world):
    from sqlalchemy import func, select
    from datetime import datetime, timezone
    from src.models import Prediction, SGPPick, User, user_predictions
    user = User(username="picker", email="picker@example.com", display_name="Picker", is_active=True)
    world.add(user)
    world.flush()
    pick = Prediction(game_id="42024031", sport="nfl", game_name="AAA @ DDD", prediction_type="moneyline",
                      pick="DDD", confidence=0.7, wager_amount=100.0)
    world.add(pick)
    world.flush()
    world.execute(user_predictions.insert().values(user_id=user.id, prediction_id=pick.id))
    world.commit()

    def pick_state():
        row = world.execute(text("SELECT game_id, pick, is_correct, is_locked, points_awarded, wager_amount, "
                                  "resolved_at FROM predictions")).all()
        return ([tuple(r) for r in row],
                world.execute(select(func.count()).select_from(user_predictions)).scalar(),
                world.execute(select(func.count()).select_from(SGPPick)).scalar())

    before = pick_state()
    vid = make_version(world, "nfl_gw_matchup_perf")
    history_odds(world, E1, minutes_before(K, 70))
    counts = live.write_live_predictions(world, minutes_before(K, 55), min_train_rows=MIN_TRAIN)
    assert counts["written"] == 1 and counts["deferred_waiting_odds"] == 1          # G2 has no price yet
    assert [r["game_id"] for r in live_rows(world, vid)] == [G1]

    # the ESPN game finishes (a home win); the grader grades the one live row
    world.execute(text("UPDATE games SET home_score = 27, away_score = 20, state = 'post', completed = true "
                        "WHERE espn_id = :e"), {"e": E1})
    world.commit()
    graded = live.grade_live_predictions(world, datetime(2024, 9, 23, 12, 0, tzinfo=timezone.utc))
    assert graded["graded"] == 1
    assert world.execute(text("SELECT count(*) FROM live_prediction_grades")).scalar() == 1

    assert pick_state() == before                     # picks, links and SGP legs are exactly as they were
    assert world.execute(select(func.count()).select_from(Prediction)).scalar() == 1


def test_the_nfl_writer_skips_nba_versions_and_counts_nothing_for_them(world):
    """15.1-07: an NBA version in the registry table is the NBA writer's, never the NFL writer's."""
    make_version(world, MATCHUP)
    fresh_odds(world, E1, E2)
    baseline = run(world, at(61))
    nba = make_version(world, "nba_gw_logit_perf", sport="nba")
    counts = run(world, at(55))
    assert counts["due"] == 2 and counts["written"] == 2 and counts["skipped_spec_mismatch"] == 0, counts
    assert baseline["due"] == 0
    assert live_rows(world, nba) == []
    assert {r["game_id"] for r in live_rows(world)} == {G1, G2}


# ----------------------------------------------------------------------- imputed ratings guard (17-02)

def test_refuses_imputed_ratings(world):
    """Training history without stored weekly fits is refused; with the fits present the same scenario writes."""
    make_version(world, LOGIT)
    fresh_odds(world, E1, E2)
    # keep only the current week's fit, so every training game's rating features are missing
    world.execute(text("DELETE FROM rating_fits WHERE NOT (season = 2024 AND week = 3)"))
    world.commit()
    counts = run(world, at(55))
    assert counts["skipped_imputed_ratings"] == 2, counts
    assert counts["written"] == 0 and live_rows(world) == []


def test_ratings_present_writes_the_same_scenario(world):
    make_version(world, LOGIT)
    fresh_odds(world, E1, E2)
    counts = run(world, at(55))
    assert counts["written"] == 2 and counts["skipped_imputed_ratings"] == 0, counts


def test_version_two_with_matching_spec_hash_writes_and_mismatched_is_skipped(world):
    ok = make_version(world, MATCHUP, 2)
    fresh_odds(world, E1, E2)
    counts = run(world, at(55))
    assert counts["written"] == 2 and counts["skipped_spec_mismatch"] == 0, counts
    assert {r["game_id"] for r in live_rows(world, ok)} == {G1, G2}
    bad = make_version(world, LOGIT, 2, spec_hash="1" * 64)
    counts = run(world, at(54))
    assert counts["skipped_spec_mismatch"] == 1 and live_rows(world, bad) == []
