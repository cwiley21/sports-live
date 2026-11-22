"""Walk-forward backtests on the 4-team mini league: no leaks, stored baselines, X-1 session discipline."""
import dataclasses
import json

import pytest
from sqlalchemy import event, func, select, text

from src.lab import backtest
from src.lab.defaults import DEFAULT_MODELS, NoHistoryError, spec_hash
from src.models import BacktestPrediction, LabRun
from tests.lab._league import kickoff_for, seed_league

KW = dict(first_test_season=2024, rating_min_plays=100, min_train_rows=4)
MODELS = ["nfl_gw_matchup_perf", "nfl_gw_logit_perf"]


@pytest.fixture
def league(lab_db):
    return seed_league(lab_db)


def _preds(db, run_id):
    return db.execute(select(BacktestPrediction).where(BacktestPrediction.run_id == run_id)
                      .order_by(BacktestPrediction.game_id)).scalars().all()


def test_registry_has_the_default_keys_and_stable_hashes():
    assert sorted(DEFAULT_MODELS) == ["nba_gw_logit_perf", "nfl_gw_blended", "nfl_gw_logit_perf",
                                      "nfl_gw_logit_wx_perf",
                                      "nfl_gw_matchup_perf"]
    for m in DEFAULT_MODELS.values():
        assert m.sport == ("nba" if m.key.startswith("nba_") else "nfl") and m.target == "home_win"
        assert spec_hash(m) == m.spec_hash and len(m.spec_hash) == 64
        json.dumps(m.to_json())  # plain JSON only
    assert DEFAULT_MODELS["nfl_gw_blended"].live_only
    assert DEFAULT_MODELS["nfl_gw_logit_wx_perf"].first_train_season == 2022
    assert DEFAULT_MODELS["nfl_gw_logit_wx_perf"].first_test_season == 2023
    perf = [m for m in DEFAULT_MODELS.values() if m.variant == "performance"]
    assert all("opening_home_no_vig" not in m.feature_keys for m in perf)


@pytest.mark.parametrize("key", MODELS)
def test_predictions_only_for_test_seasons_and_cutoff_not_after_kickoff(lab_db, league, key):
    folds = []
    run_id = backtest.run_backtest(lab_db, key, tick=folds.append, **KW)
    run = lab_db.get(LabRun, run_id)
    assert run.status == "done" and run.kind == "backtest" and run.error is None
    rows = _preds(lab_db, run_id)
    assert rows, "the mini league has played 2024 games to predict"
    assert {r.season for r in rows} == {2024}
    assert {r.game_id for r in rows} == {g for g in league.played_ids if g.startswith("2024")}  # 2024 w3 unplayed
    cutoff = {(f["season"], f["week"]): f["cutoff"] for f in folds}
    for r in rows:
        assert cutoff[(r.season, r.week)] <= r.kickoff_utc
        assert 0.0 < r.p_home < 1.0
        assert r.y_home_win in (0, 1)
        assert r.p_elo is not None and r.p_const is not None and r.p_market is not None
    assert all(f["season"] == 2024 for f in folds)


@pytest.mark.parametrize("key", MODELS)
def test_metrics_json_has_model_baselines_skill_and_interval(lab_db, league, key):
    run_id = backtest.run_backtest(lab_db, key, **KW)
    m = lab_db.get(LabRun, run_id).metrics_json
    for name in ("model", "market", "elo", "const"):
        assert m["overall"][name]["brier"] is not None
    assert m["always_home"]["accuracy"] is not None
    assert m["n_common"] == m["overall"]["market"]["n"] > 0
    assert len(m["skill_ci"]) == 2
    assert m["skill_vs_market"] is not None
    assert m["first_test_season"] == 2024 and m["last_test_season"] == 2024
    assert m["model_key"] == key and m["spec_hash"] == DEFAULT_MODELS[key].spec_hash
    assert "2024" in m["by_season"] and m["alpha"] is not None
    json.dumps(m, allow_nan=False)  # JSONB-safe: no NaN anywhere
    if key == "nfl_gw_matchup_perf":
        assert m["mae_vs_market_spread"]["n_common"] > 0
    else:
        assert m["final_fit"]["features"] == list(DEFAULT_MODELS[key].feature_keys)
        assert len(m["final_fit"]["coefficients"]) == len(m["final_fit"]["features"])


def test_outlook_track_keys_are_present_for_the_default_model(lab_db, league):
    """15-08 reads exactly these keys from the done run of nfl_gw_matchup_perf."""
    run_id = backtest.run_backtest(lab_db, "nfl_gw_matchup_perf", **KW)
    m = lab_db.get(LabRun, run_id).metrics_json
    for k in ("skill_vs_market", "skill_ci", "n_common", "first_test_season", "last_test_season"):
        assert k in m
    from src.lab.outlook import _track_block
    block = _track_block(lab_db)
    assert block["run_id"] == run_id and block["n"] == m["n_common"] and block["first_season"] == 2024


def test_rerun_writes_a_new_run_and_leaves_old_predictions_alone(lab_db, league):
    first = backtest.run_backtest(lab_db, "nfl_gw_matchup_perf", **KW)
    before = [(r.game_id, r.p_home) for r in _preds(lab_db, first)]
    second = backtest.run_backtest(lab_db, "nfl_gw_matchup_perf", **KW)
    assert second != first
    assert [(r.game_id, r.p_home) for r in _preds(lab_db, first)] == before
    assert len(_preds(lab_db, second)) == len(before)
    assert lab_db.execute(select(func.count()).select_from(LabRun)).scalar() == 2


def test_blended_model_is_refused_and_creates_no_run(lab_db, league):
    with pytest.raises(NoHistoryError):
        backtest.run_backtest(lab_db, "nfl_gw_blended", **KW)
    assert lab_db.execute(select(func.count()).select_from(LabRun)).scalar() == 0


def test_unknown_model_key_is_refused_without_echoing_it(lab_db, league):
    with pytest.raises(ValueError) as exc:
        backtest.run_backtest(lab_db, "x; DROP TABLE lab_runs", **KW)
    assert "DROP" not in str(exc.value)
    assert lab_db.execute(select(func.count()).select_from(LabRun)).scalar() == 0


def test_weather_model_trains_from_2022_never_earlier_and_reports_from_2023(lab_db, league):
    from tests.lab._pregame_helpers import add_game
    real = DEFAULT_MODELS["nfl_gw_logit_wx_perf"]
    assert real.first_train_season == 2022 and real.first_test_season == 2023
    # two 2022 games (one home win, one away win) may train; a 2021 game must never be used
    add_game(lab_db, "2022_01_BBB_AAA", 2022, 1, "AAA", "BBB", home_score=24, away_score=17)
    add_game(lab_db, "2022_01_DDD_CCC", 2022, 1, "CCC", "DDD", home_score=10, away_score=13)
    add_game(lab_db, "2021_01_CCC_AAA", 2021, 1, "AAA", "CCC", home_score=30, away_score=3)
    lab_db.commit()
    infos = []
    # 2018 is the setting default; the model's floor lifts the first reported season to 2023
    backtest.run_backtest(lab_db, real.key, tick=infos.append, first_test_season=2018, rating_min_plays=100,
                          min_train_rows=2)
    assert min(i["season"] for i in infos) == 2023
    trained = [i for i in infos if i["n_train"]]
    assert trained and all(i["train_min_season"] == 2022 for i in trained)  # 2021 never, 2022 yes
    assert all(i["train_max_kickoff"] < i["cutoff"] for i in trained)


def test_failing_build_marks_run_failed_with_a_generic_error(lab_db, league, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("SELECT secret FROM somewhere failed in Traceback")
    monkeypatch.setattr(backtest, "build_pregame_features", boom)
    with pytest.raises(RuntimeError):
        backtest.run_backtest(lab_db, "nfl_gw_logit_perf", **KW)
    run = lab_db.execute(select(LabRun)).scalar_one()
    assert run.status == "failed" and run.finished_at is not None
    assert run.error == backtest.GENERIC_ERROR
    for leak in ("Traceback", "SELECT", "secret", "File "):
        assert leak not in run.error


@pytest.mark.parametrize("key", MODELS)
def test_scrambling_later_weeks_cannot_change_an_earlier_prediction(lab_db, league, key):
    first = backtest.run_backtest(lab_db, key, **KW)
    early = "2024_01_BBB_AAA" if "2024_01_BBB_AAA" in league.game_ids else None
    early = early or next(g for g in league.played_ids if g.startswith("2024_01"))
    before = {r.game_id: r.p_home for r in _preds(lab_db, first)}
    lab_db.execute(text("UPDATE nflverse_games SET home_score = away_score + 14, away_score = home_score "
                        "WHERE season = 2024 AND week = 2"))
    lab_db.execute(text("UPDATE nflverse_team_game SET sum_epa = -sum_epa * 3 WHERE season = 2024 AND week = 2"))
    lab_db.commit()
    second = backtest.run_backtest(lab_db, key, **KW)
    after = {r.game_id: r.p_home for r in _preds(lab_db, second)}
    wk1 = [g for g in before if g.startswith("2024_01")]
    assert wk1 and all(before[g] == pytest.approx(after[g], abs=1e-12) for g in wk1)


def test_cli_run_records_cli_and_no_job(lab_db, league):
    run = lab_db.get(LabRun, backtest.run_backtest(lab_db, "nfl_gw_matchup_perf", **KW))
    assert run.created_by == "cli" and run.job_id is None


def test_handler_style_run_stores_the_job_id(lab_db, league):
    from src.jobs.runner import enqueue_job
    job, _ = enqueue_job(lab_db, None, "lab_backtest", "nfl_gw_matchup_perf")
    lab_db.commit()
    run = lab_db.get(LabRun, backtest.run_backtest(lab_db, "nfl_gw_matchup_perf", created_by="job",
                                                   job_id=job.id, **KW))
    assert run.created_by == "job" and run.job_id == job.id


def test_a_queued_run_row_is_reused_and_keeps_who_started_it(lab_db, league):
    queued = LabRun(kind="backtest", model_key="nfl_gw_matchup_perf", status="queued", created_by="cli")
    lab_db.add(queued)
    lab_db.commit()
    rid = backtest.run_backtest(lab_db, "nfl_gw_matchup_perf", run_id=queued.id, created_by="job", **KW)
    assert rid == queued.id
    lab_db.expire_all()
    row = lab_db.get(LabRun, rid)
    assert row.status == "done" and row.created_by == "cli"
    with pytest.raises(ValueError):
        backtest.run_backtest(lab_db, "nfl_gw_logit_perf", run_id=rid, **KW)  # another model's row
    original_metrics = row.metrics_json
    original_predictions = [p.id for p in _preds(lab_db, rid)]
    with pytest.raises(ValueError, match="not available"):
        backtest.run_backtest(lab_db, "nfl_gw_matchup_perf", run_id=rid, **KW)
    assert lab_db.get(LabRun, rid).metrics_json == original_metrics
    assert [p.id for p in _preds(lab_db, rid)] == original_predictions


@pytest.mark.parametrize("key,fold_fn", [("nfl_gw_logit_perf", "_fit_predict_pipeline"),
                                         ("nfl_gw_matchup_perf", "_predict_matchup")])
def test_x1_no_transaction_and_no_sql_while_folds_run(lab_db, league, monkeypatch, key, fold_fn):
    """13.1 kills sessions idle in a transaction for 60 s: the fold loop must hold none and issue no SQL."""
    engine = lab_db.get_bind()
    counter = {"n": 0}

    def count(*args, **kwargs):
        counter["n"] += 1

    event.listen(engine, "before_cursor_execute", count)
    seen = []
    original = getattr(backtest, fold_fn)

    def spy(*args, **kwargs):
        seen.append((lab_db.in_transaction(), counter["n"]))
        return original(*args, **kwargs)

    monkeypatch.setattr(backtest, fold_fn, spy)
    try:
        backtest.run_backtest(lab_db, key, **KW)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(seen) >= 2, "the league has two test weeks"
    assert seen[0][0] is False and all(not in_tx for in_tx, _ in seen)
    assert seen[0][1] == seen[-1][1], "no statement may reach the database between the first and last fold"


def test_matchup_inputs_ignore_a_stale_stored_fit_when_a_refit_is_impossible(lab_db, league):
    """WR-02: the builder drops a fit built with another alpha, and the matchup fold must not score from it
    either. With too few plays to refit, the stale row stays in the table but no fold may load it."""
    model = DEFAULT_MODELS["nfl_gw_matchup_perf"]
    first = backtest._load_inputs(lab_db, model, 2024, None, 100)
    assert first.fits and first.alphas == [200.0]
    pair = sorted(first.fits)[0]
    lab_db.execute(text("UPDATE rating_fits SET alpha = 1.0 WHERE season = :s AND week = :w"),
                   {"s": pair[0], "w": pair[1]})
    lab_db.commit()
    second = backtest._load_inputs(lab_db, model, 2024, None, 10 ** 9)   # no refit is possible
    assert pair not in second.fits
    assert set(second.fits) == set(first.fits) - {pair}
    assert second.alphas == [200.0]                                        # the stale alpha is not reported


def test_weather_model_summary_records_feature_coverage_and_says_it_cannot_measure_weather(lab_db, league):
    """WR-03: no forecasts were captured in the mini league, so the weather columns are all NaN in the backtest."""
    run_id = backtest.run_backtest(lab_db, "nfl_gw_logit_wx_perf", **KW)
    m = lab_db.get(LabRun, run_id).metrics_json
    cov = m["feature_coverage"]
    assert set(cov) == set(DEFAULT_MODELS["nfl_gw_logit_wx_perf"].feature_keys)
    assert all(cov[k] == 0.0 for k in ("wx_temp_f", "wx_wind_mph", "wx_precip_prob"))
    assert cov["elo_diff"] == 1.0 and 0.0 < cov["wx_indoor"] <= 1.0
    assert "does not measure what weather adds" in m["weather_evidence"]
    other = lab_db.get(LabRun, backtest.run_backtest(lab_db, "nfl_gw_logit_perf", **KW)).metrics_json
    assert "weather_evidence" not in other and other["feature_coverage"]["elo_diff"] == 1.0


def test_the_weather_model_is_labelled_for_what_its_backtest_can_show():
    from src.lab.versions import display_name
    assert "live capture only" in display_name("nfl_gw_logit_wx_perf")
    assert "captured live" in DEFAULT_MODELS["nfl_gw_logit_wx_perf"].recipe["note"]
