"""NBA walk-forward backtest on a synthetic multi-season league (plan 15.1-04)."""
import pytest
from sqlalchemy import select

from src.lab import backtest
from src.lab.backtest import BacktestError
from src.lab.defaults import DEFAULT_MODELS, get_model
from src.lab.nba.features import NBA_FEATURE_KEYS
from src.lab.versions import display_name
from src.models import BacktestPrediction, LabRun
from tests.lab._nba_helpers import seed_nba_seasons

KEY = "nba_gw_logit_perf"
KW = dict(first_test_season=2020, min_train_rows=100)


def _preds(db, run_id):
    return db.execute(select(BacktestPrediction).where(BacktestPrediction.run_id == run_id)
                      .order_by(BacktestPrediction.game_id)).scalars().all()


def _run(db, key=KEY, **kw):
    rid = backtest.run_backtest(db, key, **{**KW, **kw})
    db.expire_all()
    return rid, db.get(LabRun, rid)


@pytest.fixture
def league(lab_db):
    return seed_nba_seasons(lab_db, [2019, 2020, 2021])


def test_registry_entry():
    m = get_model(KEY)
    assert (m.sport, m.target, m.variant, m.kind, m.live_only) == ("nba", "home_win", "performance", "pipeline", False)
    assert (m.first_train_season, m.first_test_season) == (2017, 2019)
    assert m.feature_keys == NBA_FEATURE_KEYS or set(m.feature_keys) == set(NBA_FEATURE_KEYS)
    assert tuple(m.feature_keys) == ("nba_elo_diff", "nba_net_rtg_season_diff", "nba_net_rtg_l10_diff",
                                     "nba_rest_diff", "nba_b2b_home", "nba_b2b_away")
    assert len(m.spec_hash) == 64 and m.spec_hash == DEFAULT_MODELS[KEY].spec_hash
    assert display_name(KEY) == "NBA logistic win model"


def test_backtest_runs_end_to_end(lab_db, league):
    rid, run = _run(lab_db)
    assert run.status == "done" and run.error is None
    rows = _preds(lab_db, rid)
    tested = [e for s in (2020, 2021) for e in league.by_season[s]]
    assert 0 < len(rows) <= len(tested)
    assert all(isinstance(r.game_id, str) and r.game_id in league.pks for r in rows)
    assert {r.season for r in rows} <= {2020, 2021}
    assert run.metrics_json["n_predictions"] == len(rows)


def test_blended_nfl_model_still_refused(lab_db):
    from src.lab.defaults import NoHistoryError
    with pytest.raises(NoHistoryError):
        backtest.run_backtest(lab_db, "nfl_gw_blended")


def test_short_history_shortens_the_window(lab_db):
    seed_nba_seasons(lab_db, [2025, 2026])
    rid, run = _run(lab_db, first_test_season=2019, min_train_rows=100)
    assert run.status == "done"
    m = run.metrics_json
    assert m["first_test_season"] == 2026 and m["effective_first_test_season"] == 2026
    assert {r.season for r in _preds(lab_db, rid)} == {2026}


def test_one_season_league_fails_with_a_safe_message(lab_db):
    seed_nba_seasons(lab_db, [2026])
    with pytest.raises(BacktestError):
        backtest.run_backtest(lab_db, KEY, first_test_season=2019, min_train_rows=100)
    lab_db.expire_all()
    run = lab_db.execute(select(LabRun)).scalar_one()
    assert run.status == "failed" and run.error == "no completed games in the test period"
    assert lab_db.execute(select(BacktestPrediction)).first() is None


# ---------------------------------------------------------------------------
# Task 2: baselines, summary schema, ticks
# ---------------------------------------------------------------------------

from datetime import timedelta  # noqa: E402

import numpy as np  # noqa: E402

from src.lab.availability import training_bound  # noqa: E402
from src.lab.baselines.market import no_vig_home  # noqa: E402
from src.lab.nba.features import block_key, build_nba_features  # noqa: E402
from src.models import Game, GameOddsHistory  # noqa: E402

SUMMARY_KEYS = {"model_key", "variant", "spec_hash", "n_predictions", "n_folds", "skipped_folds",
                "first_test_season", "last_test_season", "skill_vs_market", "skill_ci", "n_common",
                "skill_ci_includes_zero", "overall", "common", "by_season", "always_home", "feature_coverage",
                "elapsed_seconds", "note"}


def _odds(db, gid, fetched, home_ml, away_ml):
    db.add(GameOddsHistory(game_id=gid, sport="nba", home_ml_odds=home_ml, away_ml_odds=away_ml,
                           content_hash=f"{gid}-{fetched.isoformat()}"[:40], fetched_at=fetched))


def test_p_elo_matches_the_feature(lab_db, league):
    rid, _ = _run(lab_db)
    feats, _ = build_nba_features(lab_db, game_ids=league.espn_ids, feature_keys=["nba_elo_diff"])
    for r in _preds(lab_db, rid)[:40]:
        d = float(feats.loc[r.game_id, "nba_elo_diff"])
        assert r.p_elo == pytest.approx(1 / (1 + 10 ** (-d / 400)))


def test_p_const_is_the_expanding_home_rate_before_the_block(lab_db, league):
    rid, _ = _run(lab_db)
    rows = _preds(lab_db, rid)
    games = {g.espn_id: g for g in lab_db.execute(select(Game).where(Game.sport == "nba")).scalars()}
    row = rows[len(rows) // 2]
    block = block_key(games[row.game_id].game_date)
    same = [g for g in games.values() if g.season == row.season and block_key(g.game_date) == block]
    cutoff = min(g.game_date for g in same)
    bound = training_bound(cutoff.replace(tzinfo=None)) if hasattr(cutoff, "tzinfo") else None
    prior = [g for g in games.values() if g.game_date < bound]
    expected = sum(g.home_score > g.away_score for g in prior) / len(prior)
    assert row.p_const == pytest.approx(expected)


def test_p_market_uses_only_snapshots_at_or_before_tip(lab_db, league):
    a, b, c = league.by_season[2021][40], league.by_season[2021][41], league.by_season[2021][42]
    tip_a, tip_b = league.tips[a], league.tips[b]
    _odds(lab_db, a, tip_a - timedelta(hours=5), -200, 170)
    _odds(lab_db, a, tip_a - timedelta(hours=1), -150, 130)      # latest pregame snapshot wins
    _odds(lab_db, a, tip_a + timedelta(hours=1), 500, -700)      # after tip-off: ignored
    _odds(lab_db, b, tip_b + timedelta(minutes=1), -110, -110)   # only a later snapshot: no market price
    lab_db.commit()
    rid, run = _run(lab_db)
    by = {r.game_id: r for r in _preds(lab_db, rid)}
    assert by[a].p_market == pytest.approx(no_vig_home(-150, 130))
    assert by[b].p_market is None and by[c].p_market is None
    assert run.metrics_json["n_common"] == 1 and run.metrics_json["common"]["model"]["n"] == 1


def test_summary_has_every_documented_key_and_no_market_means_no_skill(lab_db, league):
    _, run = _run(lab_db)
    m = run.metrics_json
    assert SUMMARY_KEYS <= set(m)
    assert m["skill_vs_market"] is None and m["n_common"] == 0 and m["common"] is None
    assert m["first_test_season"] == 2020 and m["last_test_season"] == 2021
    assert set(m["by_season"]) == {"2020", "2021"} and "benchmark only" in m["note"]
    assert 0.0 < m["overall"]["model"]["brier"] < 0.3


def test_tick_once_per_fold_without_rows_and_skips_thin_folds(lab_db, league, monkeypatch):
    from src.lab.nba import backtest as nba_bt
    monkeypatch.setattr(nba_bt, "_effective_first_test", lambda *a: 2019)  # force folds with thin training sets
    ticks = []
    rid = backtest.run_backtest(lab_db, KEY, tick=ticks.append, first_test_season=2019, min_train_rows=100)
    lab_db.expire_all()
    run = lab_db.get(LabRun, rid)
    assert len(ticks) == run.metrics_json["n_folds"] and ticks
    assert all({"season", "week", "cutoff", "n_train", "n_test"} <= set(t) for t in ticks)
    assert all(not isinstance(v, (list, np.ndarray)) for t in ticks for v in t.values())
    assert run.metrics_json["skipped_folds"] >= 1
    assert all(t["n_train"] >= 100 for t in ticks[run.metrics_json["skipped_folds"]:])


# ---------------------------------------------------------------------------
# Task 3: fold and leakage guarantees
# ---------------------------------------------------------------------------

from src.lab import predict  # noqa: E402


def test_training_rows_all_before_training_bound(lab_db, league):
    ticks = []
    backtest.run_backtest(lab_db, KEY, tick=ticks.append, **KW)
    trained = [t for t in ticks if t["train_max_kickoff"] is not None]
    assert trained and len(ticks) > 10
    for t in ticks:
        if t["train_max_kickoff"] is not None:
            assert t["train_max_kickoff"] < training_bound(t["cutoff"])
        assert t["n_train"] >= 0 and t["train_min_season"] in (None, 2019, 2020, 2021)


def test_later_block_poison_does_not_move_earlier_predictions(lab_db, league):
    first, _ = _run(lab_db)
    before = {r.game_id: r.p_home for r in _preds(lab_db, first)}
    last_id = league.by_season[2021][-1]
    last_block = block_key(league.tips[last_id])
    game = lab_db.execute(select(Game).where(Game.espn_id == last_id)).scalar_one()
    game.home_score, game.away_score = game.away_score + 40, game.home_score  # flip the final result
    lab_db.commit()
    second, _ = _run(lab_db)
    after = {r.game_id: r.p_home for r in _preds(lab_db, second)}
    assert set(before) == set(after)
    earlier = [g for g in before if block_key(league.tips[g]) != last_block]
    assert earlier and all(before[g] == after[g] for g in earlier)


def test_the_imputer_and_scaler_see_only_training_rows_and_only_the_six_features(lab_db, league, monkeypatch):
    seen = []
    real = predict.fit_predict_pipeline

    def spy(model_def, features, labels, train_mask, test_index):
        seen.append((list(features.columns), np.asarray(train_mask), np.asarray(test_index)))
        return real(model_def, features, labels, train_mask, test_index)

    monkeypatch.setattr(predict, "fit_predict_pipeline", spy)
    backtest.run_backtest(lab_db, KEY, **KW)
    assert seen
    for columns, train, test in seen:
        assert columns == list(get_model(KEY).feature_keys)  # no market column ever reaches the fit
        assert not set(train.tolist()) & set(test.tolist()) and train.max() < test.min()
