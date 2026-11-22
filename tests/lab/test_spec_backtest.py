"""Spec-driven backtest engine: end to end on the NFL mini league, stale specs, hash checks, ties."""
import json

import numpy as np
import pytest
from sqlalchemy import select

from src.lab import spec_backtest
from src.lab.backtest import GENERIC_ERROR, BacktestError
from src.lab.spec import validate_spec
from src.models import LabRun, LabRunPrediction, NflverseGame
from tests.lab._league import seed_league

RAW = {"sport": "nfl", "target": "home_win", "variant": "performance", "features": ["elo_diff", "rest_diff"],
       "first_test_season": 2024, "model_type": "logistic"}


@pytest.fixture
def league(lab_db):
    return seed_league(lab_db)


def make_run(db, raw=None, **overrides):
    """A queued lab_runs row for a spec, as the API would create it."""
    spec = validate_spec(raw or RAW)
    row = LabRun(kind="backtest", model_key=spec.model_key, spec_json=spec.canonical_dict(),
                 spec_hash=overrides.pop("spec_hash", spec.spec_hash), status="queued", created_by="test",
                 **overrides)
    db.add(row)
    db.commit()
    return int(row.id)


def run(db, run_id, **kw):
    kw.setdefault("min_train_rows", 4)
    rid = spec_backtest.run_spec_backtest(db, run_id, **kw)
    db.expire_all()
    return rid, db.get(LabRun, rid)


def preds(db, run_id):
    return db.execute(select(LabRunPrediction).where(LabRunPrediction.run_id == run_id)
                      .order_by(LabRunPrediction.game_id)).scalars().all()


def test_nfl_home_win_spec_runs_end_to_end(lab_db, league):
    rid, row = run(lab_db, make_run(lab_db))
    assert row.status == "done" and row.error is None and row.finished_at is not None
    rows = preds(lab_db, rid)
    assert rows and {r.season for r in rows} == {2024}
    assert {r.game_id for r in rows} == {g for g in league.played_ids if g.startswith("2024")}
    for r in rows:
        assert r.entity_id == "" and r.y in (0.0, 1.0) and 0.0 < r.p < 1.0 and r.y_hat is None
        assert r.p_market is not None and r.p_elo is not None and r.p_const is not None
    m = row.metrics_json
    assert m["results_version"] == 2
    for key in ("n_predictions", "first_test_season", "last_test_season", "overall", "skill_vs_market",
                "skill_ci", "n_common"):
        assert key in m
    assert m["n_predictions"] == len(rows) and m["skill_vs_market"] is not None
    json.dumps(m, allow_nan=False)


def test_stale_spec_fails_with_the_fixed_message_and_writes_no_predictions(lab_db, league):
    raw = dict(RAW, features=["elo_diff", "not_a_feature"])
    row = LabRun(kind="backtest", model_key="lab_x", spec_json=raw, spec_hash="0" * 64, status="queued")
    lab_db.add(row)
    lab_db.commit()
    rid = row.id
    with pytest.raises(BacktestError):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4)
    lab_db.expire_all()
    run_row = lab_db.get(LabRun, rid)
    assert run_row.status == "failed" and run_row.error == "the experiment is no longer valid"
    assert preds(lab_db, rid) == []


def test_hash_mismatch_fails_with_a_fixed_message(lab_db, league):
    rid = make_run(lab_db, spec_hash="f" * 64)
    with pytest.raises(BacktestError):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4)
    lab_db.expire_all()
    row = lab_db.get(LabRun, rid)
    assert row.status == "failed" and row.error == "the experiment does not match its stored hash"
    assert preds(lab_db, rid) == []


def test_a_run_that_is_not_queued_is_refused_without_changes(lab_db, league):
    rid, _ = run(lab_db, make_run(lab_db))
    with pytest.raises(ValueError):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4)


def test_unexpected_errors_store_only_the_generic_message(lab_db, league, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(spec_backtest, "build_pipeline", boom)
    rid = make_run(lab_db)
    with pytest.raises(RuntimeError):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4)
    lab_db.expire_all()
    row = lab_db.get(LabRun, rid)
    assert row.status == "failed" and row.error == GENERIC_ERROR and "secret" not in row.error


def test_ties_are_excluded_from_home_win_labels_and_counted(lab_db, league):
    game = lab_db.execute(select(NflverseGame).where(NflverseGame.game_id == "2024_01_BBB_AAA")).scalar_one_or_none()
    if game is None:
        game = lab_db.execute(select(NflverseGame).where(NflverseGame.season == 2024, NflverseGame.week == 1)
                              ).scalars().first()
    game.away_score = game.home_score
    lab_db.commit()
    tied = game.game_id
    rid, row = run(lab_db, make_run(lab_db))
    assert row.status == "done" and row.metrics_json["n_ties_excluded"] == 1
    assert tied not in {r.game_id for r in preds(lab_db, rid)}


# ---------------------------------------------------------------------------
# Task 2: continuous targets, market-line baselines, NBA adapter, model families
# ---------------------------------------------------------------------------

from datetime import timedelta  # noqa: E402

from src.lab.pregame.nfl_adapter import labels_for  # noqa: E402
from src.models import GameOddsHistory  # noqa: E402
from tests.lab._nba_helpers import seed_nba_seasons  # noqa: E402

NFL_FEATS = ["elo_diff", "rest_diff"]


def _keys_named(obj, name):
    """Every dict key at any depth that contains the name."""
    if isinstance(obj, dict):
        return [k for k in obj if name in str(k)] + [x for v in obj.values() for x in _keys_named(v, name)]
    if isinstance(obj, list):
        return [x for v in obj for x in _keys_named(v, name)]
    return []


def nfl_raw(target, model_type, params=None):
    raw = {"sport": "nfl", "target": target, "variant": "performance", "features": NFL_FEATS,
           "first_test_season": 2024, "model_type": model_type}
    if params:
        raw["params"] = params
    return raw


def test_labels_use_the_canonical_signs_on_a_hand_made_game():
    assert labels_for("home_margin", [27], [20]).tolist() == [7.0]    # home minus away
    assert labels_for("total_points", [27], [20]).tolist() == [47.0]  # home plus away
    assert labels_for("home_win", [27, 20], [20, 27]).tolist() == [1.0, 0.0]


@pytest.mark.parametrize("target", ["home_margin", "total_points"])
def test_nfl_continuous_runs_store_points_metrics_and_market_baselines(lab_db, league, target):
    rid, row = run(lab_db, make_run(lab_db, nfl_raw(target, "ridge")))
    assert row.status == "done"
    m = row.metrics_json
    assert m["results_version"] == 2 and m["target_kind"] == "continuous"
    assert m["metrics"]["model"]["mae"] is not None
    assert m["metrics"]["baselines"]["train_mean"]["n"] > 0 and m["metrics"]["baselines"]["market"]["n"] > 0
    assert m["metrics"]["vs_baseline"]["market"]["ci"] is not None
    assert "points" in m["note"] and "calibration" not in m
    assert "brier" not in m and not m.get("skill_vs_market") and "overall" not in m
    assert not _keys_named(m, "brier")
    games = {g.game_id: g for g in lab_db.execute(select(NflverseGame)).scalars()}
    for r in preds(lab_db, rid):
        g = games[r.game_id]
        want = (g.home_score - g.away_score) if target == "home_margin" else (g.home_score + g.away_score)
        assert r.y == want and r.y_hat is not None and r.p is None and r.p_const is not None


def test_market_baseline_is_null_without_a_stored_line_and_present_with_one(lab_db, league):
    victim = lab_db.execute(select(NflverseGame).where(NflverseGame.season == 2024, NflverseGame.week == 1)
                            ).scalars().first()
    victim.home_spread = None
    lab_db.commit()
    rid, row = run(lab_db, make_run(lab_db, nfl_raw("home_margin", "ridge")))
    by_game = {r.game_id: r for r in preds(lab_db, rid)}
    assert (by_game[victim.game_id].extra_json or {}).get("market_line") is None
    others = [r for g, r in by_game.items() if g != victim.game_id]
    assert others and all(r.extra_json["market_line"] is not None for r in others)
    games = {g.game_id: g for g in lab_db.execute(select(NflverseGame)).scalars()}
    for r in others:
        assert r.extra_json["market_line"] == -games[r.game_id].home_spread
    assert row.metrics_json["metrics"]["vs_baseline"]["market"]["n_common"] == len(others)


@pytest.mark.parametrize("target,model_type,params", [
    ("home_win", "logistic", {"C": 0.5, "l1_ratio": 0.5}),
    ("home_win", "lightgbm", {"min_child_samples": 5, "n_estimators": 20}),
    ("home_margin", "linear", None),
    ("home_margin", "ridge", {"alpha": 5.0}),
    ("home_margin", "lasso", {"alpha": 0.05}),
    ("total_points", "elastic_net", {"alpha": 0.1, "l1_ratio": 0.5}),
    ("total_points", "lightgbm", {"min_child_samples": 5, "n_estimators": 20}),
])
def test_every_model_family_runs_through_the_engine(lab_db, league, target, model_type, params):
    rid, row = run(lab_db, make_run(lab_db, nfl_raw(target, model_type, params)))
    assert row.status == "done", row.error
    assert row.metrics_json["model_type"] == model_type and preds(lab_db, rid)


def _seed_nba_odds(db, league, upto):
    """Pre-tip snapshots for the first N ESPN ids, plus a later-than-tip one that must be ignored."""
    for i, eid in enumerate(league.espn_ids[:upto]):
        tip = league.tips[eid]
        db.add(GameOddsHistory(game_id=eid, sport="nba", home_ml_odds=-150, away_ml_odds=130, spread=-3.5,
                               total=221.5, content_hash=f"a{i}", fetched_at=tip - timedelta(hours=3)))
        db.add(GameOddsHistory(game_id=eid, sport="nba", home_ml_odds=300, away_ml_odds=-400, spread=9.0,
                               total=180.0, content_hash=f"b{i}", fetched_at=tip + timedelta(hours=1)))
    db.commit()


def nba_raw(target, model_type="logistic"):
    return {"sport": "nba", "target": target, "variant": "performance",
            "features": ["nba_elo_diff", "nba_rest_diff"], "first_test_season": 2020, "model_type": model_type}


@pytest.fixture
def nba(lab_db):
    league = seed_nba_seasons(lab_db, [2019, 2020, 2021])
    _seed_nba_odds(lab_db, league, 100000)
    return league


def test_nba_home_win_uses_pre_tip_moneyline_and_elo(lab_db, nba):
    rid, row = run(lab_db, make_run(lab_db, nba_raw("home_win")), min_train_rows=100)
    assert row.status == "done", row.error
    rows = preds(lab_db, rid)
    assert rows and {r.season for r in rows} <= {2020, 2021} and all(r.game_id in nba.pks for r in rows)
    assert all(r.p_market is not None and r.p_elo is not None for r in rows)
    ih, ia = 150 / 250, 100 / 230  # -150 and +130 implied probabilities; the after-tip snapshot is ignored
    assert rows[0].p_market == pytest.approx(ih / (ih + ia))


@pytest.mark.parametrize("target,line", [("home_margin", 3.5), ("total_points", 221.5)])
def test_nba_continuous_targets_use_spread_and_total_lines(lab_db, nba, target, line):
    rid, row = run(lab_db, make_run(lab_db, nba_raw(target, "ridge")), min_train_rows=100)
    assert row.status == "done", row.error
    rows = preds(lab_db, rid)
    assert rows and all(r.extra_json["market_line"] == line for r in rows)
    assert row.metrics_json["metrics"]["vs_baseline"]["market"]["n_common"] == len(rows)


def test_nba_game_without_a_snapshot_has_null_market_columns(lab_db):
    league = seed_nba_seasons(lab_db, [2019, 2020, 2021])
    _seed_nba_odds(lab_db, league, 0)
    rid, row = run(lab_db, make_run(lab_db, nba_raw("home_win")), min_train_rows=100)
    rows = preds(lab_db, rid)
    assert rows and all(r.p_market is None for r in rows) and all(r.p_elo is not None for r in rows)
    assert row.metrics_json["n_common"] == 0 and row.metrics_json["skill_vs_market"] is None


class _DupAdapter:
    """Wraps the NFL adapter and duplicates every row under a second entity id (same game, same block)."""
    sport, entity, min_train_rows = "nfl", "game", 4

    def __init__(self, inner):
        self.inner = inner

    def load(self, db, spec, first_test, **kw):
        import pandas as pd
        data = self.inner.load(db, spec, first_test, **kw)
        a, b = data.rows.copy(), data.rows.copy()
        a["entity_id"], b["entity_id"] = "a", "b"
        a["_pos"], b["_pos"] = range(len(a)), range(len(b))
        rows = pd.concat([a, b]).sort_values(["kickoff_utc", "game_id", "entity_id"], kind="stable")
        feats = data.features.iloc[rows.pop("_pos").to_numpy()].reset_index(drop=True)
        return type(data)(rows=rows.reset_index(drop=True), features=feats, coverage=data.coverage)


def test_all_rows_of_one_game_fall_in_one_fold(lab_db, league, monkeypatch):
    from src.lab import adapters
    snapshot = dict(adapters._ADAPTERS)
    seen = []
    real = spec_backtest.walk_forward_folds

    def recording(*a, **k):
        for fold in real(*a, **k):
            seen.append(fold)
            yield fold

    try:
        adapters.register_adapter(_DupAdapter(snapshot[("nfl", "game")]))
        monkeypatch.setattr(spec_backtest, "walk_forward_folds", recording)
        rid, row = run(lab_db, make_run(lab_db))
    finally:
        adapters._ADAPTERS.clear()
        adapters._ADAPTERS.update(snapshot)
    assert row.status == "done" and seen
    stored = preds(lab_db, rid)
    assert {r.entity_id for r in stored} == {"a", "b"}
    assert len(stored) == 2 * len({r.game_id for r in stored})
    by_game_block = {}
    for r in stored:
        by_game_block.setdefault(r.game_id, set()).add((r.season, r.block))
    assert all(len(v) == 1 for v in by_game_block.values())
    tested = [set(f.test_idx.tolist()) for f in seen]
    assert all(not (a & b) for i, a in enumerate(tested) for b in tested[i + 1:])  # each row tested in one fold


# ---------------------------------------------------------------------------
# Task 3: interpretation, artifact, fold records, progress, blended coverage, leakage proofs
# ---------------------------------------------------------------------------

import numpy as np  # noqa: E402

from src.lab import adapters, serialize  # noqa: E402
from src.lab.availability import training_bound  # noqa: E402
from tests.lab._pregame_helpers import add_odds  # noqa: E402


class Recorder:
    """Spies on the folds and on every pipeline fit (what rows each fit saw, and during which fold)."""

    def __init__(self, monkeypatch):
        self.folds, self.fits, self.current = [], [], {"fold": None}
        real_folds, real_build = spec_backtest.walk_forward_folds, spec_backtest.build_pipeline
        real_fit_predict = spec_backtest._fit_predict

        def folds(*a, **k):
            for fold in real_folds(*a, **k):
                self.folds.append(fold)
                yield fold

        def fit_predict(spec, kind, X, y, train_idx, test_idx):
            # the engine materializes the fold list up front (folds_total), so the fold is found by its test rows
            self.current["fold"] = next(f for f in self.folds if np.array_equal(f.test_idx, test_idx))
            try:
                return real_fit_predict(spec, kind, X, y, train_idx, test_idx)
            finally:
                self.current["fold"] = None  # any later fit is the final, whole-history fit

        def build(*a, **k):
            pipe = real_build(*a, **k)
            real_fit = pipe.fit

            def fit(X, y, *args, **kw):
                self.fits.append({"fold": self.current["fold"], "index": np.asarray(X.index), "X": X.copy(),
                                  "pipe": pipe})
                return real_fit(X, y, *args, **kw)

            pipe.fit = fit
            return pipe

        monkeypatch.setattr(spec_backtest, "walk_forward_folds", folds)
        monkeypatch.setattr(spec_backtest, "_fit_predict", fit_predict)
        monkeypatch.setattr(spec_backtest, "build_pipeline", build)


def kickoffs(db):
    games = db.execute(select(NflverseGame).where(NflverseGame.season_type == "REG",
                                                  NflverseGame.home_score.is_not(None))
                       .order_by(NflverseGame.kickoff_utc, NflverseGame.game_id)).scalars().all()
    return [g.kickoff_utc for g in games]


def test_a_run_that_fails_after_writing_some_seasons_keeps_no_predictions(lab_db, league, monkeypatch):
    real_write = spec_backtest._write_predictions

    def write_then_fail(db, *a, **k):
        assert real_write(db, *a, **k) > 0                   # every season is committed on its own
        raise RuntimeError("disk full")

    monkeypatch.setattr(spec_backtest, "_write_predictions", write_then_fail)
    rid = make_run(lab_db)
    with pytest.raises(RuntimeError):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4)
    lab_db.expire_all()
    assert lab_db.get(LabRun, rid).status == "failed"
    assert preds(lab_db, rid) == []


def test_training_rows_all_before_training_bound(lab_db, league, monkeypatch):
    rec = Recorder(monkeypatch)
    rid, row = run(lab_db, make_run(lab_db))
    assert row.status == "done" and rec.fits
    kick = kickoffs(lab_db)
    fold_fits = [f for f in rec.fits if f["fold"] is not None]
    assert fold_fits
    for f in fold_fits:
        bound = training_bound(f["fold"].cutoff)
        assert max(kick[i] for i in f["index"]) < bound
        assert not set(f["index"].tolist()) & set(f["fold"].test_idx.tolist())  # no test row in any fit


def test_later_labels_poison_does_not_move_earlier_predictions(lab_db, league):
    rid1, _ = run(lab_db, make_run(lab_db))
    before = {r.game_id: (r.p, r.y) for r in preds(lab_db, rid1)}
    later = [g for g in lab_db.execute(select(NflverseGame).where(NflverseGame.season == 2024,
                                                                   NflverseGame.week == 2)).scalars()]
    assert later
    for g in later:  # reverse the result of every game in the last played block
        g.home_score, g.away_score = g.away_score, g.home_score
    lab_db.commit()
    rid2, row2 = run(lab_db, make_run(lab_db))
    assert row2.status == "done"
    after = {r.game_id: (r.p, r.y) for r in preds(lab_db, rid2)}
    first_block = {g for g in before if g.startswith("2024_01")}
    assert first_block and set(after) == set(before)
    for game in first_block:
        assert after[game] == before[game]  # identical, not merely close
    assert any(after[g][1] != before[g][1] for g in before if g.startswith("2024_02"))  # the poison landed


def test_features_frame_has_exactly_the_spec_columns(lab_db, league, monkeypatch):
    rec = Recorder(monkeypatch)
    run(lab_db, make_run(lab_db))
    for f in rec.fits:
        assert list(f["X"].columns) == NFL_FEATS  # no market column or line can reach a fit


def test_interpret_calibration_and_fold_records_for_a_binary_run(lab_db, league):
    ticks = []
    rid, row = run(lab_db, make_run(lab_db), tick=ticks.append, min_train_rows=7)
    m = row.metrics_json
    assert m["interpret"]["method"].startswith("signed coefficient") and "intercept" in m["interpret"]
    assert [i["feature"] for i in m["interpret"]["items"]] == NFL_FEATS
    assert 0 < len(m["calibration"]) <= 10
    assert [f["status"] for f in m["folds"]] == ["skipped", "ok"] and m["skipped_folds"] == 1
    assert all(set(f) == {"season", "block", "cutoff", "n_train", "n_test", "status"} for f in m["folds"])
    assert len(ticks) == len(m["folds"]) == m["n_folds"]
    assert all(set(t) == {"season", "block", "cutoff", "n_train", "n_test", "status", "folds_total"} for t in ticks)
    assert all(t["folds_total"] == len(ticks) for t in ticks)            # known from the first tick on
    assert m["n_final_train"] > 0


def test_a_raising_tick_fails_the_run_with_the_generic_message(lab_db, league):
    def bad(info):
        raise RuntimeError("secret detail")

    rid = make_run(lab_db)
    with pytest.raises(RuntimeError):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4, tick=bad)
    lab_db.expire_all()
    row = lab_db.get(LabRun, rid)
    assert row.status == "failed" and row.error == GENERIC_ERROR and preds(lab_db, rid) == []


def test_folds_above_the_cap_are_summarized_per_season():
    folds = [{"season": 2020 + i // 300, "block": i, "cutoff": "x", "n_train": i, "n_test": 3,
              "status": "ok" if i % 5 else "skipped"} for i in range(600)]
    rows, summarized = spec_backtest._fold_records(folds)
    assert summarized and [r["season"] for r in rows] == [2020, 2021]
    assert sum(r["n_folds"] for r in rows) == 600 and sum(r["n_skipped"] for r in rows) == 120
    small, flag = spec_backtest._fold_records(folds[:10])
    assert not flag and len(small) == 10


def test_lightgbm_run_stores_gain_importance(lab_db, league):
    raw = nfl_raw("home_margin", "lightgbm", {"min_child_samples": 5, "n_estimators": 20})
    rid, row = run(lab_db, make_run(lab_db, raw))
    assert row.status == "done" and "gain" in row.metrics_json["interpret"]["method"]
    assert [i["feature"] for i in row.metrics_json["interpret"]["items"]] == NFL_FEATS


def test_ridge_artifact_verifies_and_replays_the_final_fit(lab_db, league, monkeypatch):
    rec = Recorder(monkeypatch)
    rid, row = run(lab_db, make_run(lab_db, nfl_raw("home_margin", "ridge")))
    env = row.metrics_json["artifact"]
    serialize.verify_artifact(env)
    final = [f for f in rec.fits if f["fold"] is None]
    assert len(final) == 1
    got = serialize.predict_artifact(env, final[0]["X"])
    assert np.max(np.abs(got - final[0]["pipe"].predict(final[0]["X"]))) <= 1e-9
    assert env["spec_hash"] == row.spec_hash and env["features"] == NFL_FEATS and "artifact_note" not in row.metrics_json


def test_oversize_artifact_is_dropped_with_a_note_and_the_run_still_ends_done(lab_db, league, monkeypatch):
    monkeypatch.setattr(serialize, "MAX_ARTIFACT_BYTES", 100)
    rid, row = run(lab_db, make_run(lab_db, nfl_raw("home_margin", "ridge")))
    m = row.metrics_json
    assert row.status == "done" and "artifact" not in m and m["artifact_note"] == "not frozen: model too large"
    assert m["interpret"]["items"]


def test_failed_replay_drops_the_artifact_with_a_note(lab_db, league, monkeypatch):
    monkeypatch.setattr(serialize, "verify_replay", lambda *a, **k: False)
    rid, row = run(lab_db, make_run(lab_db))
    assert row.status == "done" and "artifact" not in row.metrics_json
    assert row.metrics_json["artifact_note"] == "not frozen: replay check failed"


BLENDED = {"sport": "nfl", "target": "home_win", "variant": "blended",
           "features": ["elo_diff", "opening_home_no_vig"], "first_test_season": 2024, "model_type": "logistic"}


def _seed_opening(db, league, skip=()):
    for fx in league.fixtures:
        if fx["played"] and fx["game_id"] not in skip:
            kick = fx["kickoff"].replace(tzinfo=None)
            add_odds(db, fx["espn"], kick - timedelta(days=3), fx["home_ml"], fx["away_ml"])
    db.commit()


def test_blended_reports_opening_line_coverage(lab_db, league, monkeypatch):
    skip = tuple(sorted(g for g in league.played_ids if g.startswith("2023_01")))  # no opening line for these
    _seed_opening(lab_db, league, skip=skip)
    monkeypatch.setattr(spec_backtest, "MIN_BLENDED_ROWS", 4)
    rid, row = run(lab_db, make_run(lab_db, BLENDED))
    assert row.status == "done", row.error
    cov = row.metrics_json["opening_line_coverage"]
    played = len([fx for fx in league.fixtures if fx["played"]])
    assert cov["n_rows_total"] == played and cov["n_rows_with_opening"] == played - len(skip)
    assert cov["share"] == pytest.approx(cov["n_rows_with_opening"] / played)
    assert not set(skip) & {r.game_id for r in preds(lab_db, rid)}
    assert row.metrics_json["feature_coverage"]["opening_home_no_vig"] == 1.0


def test_blended_with_too_few_opening_lines_fails_with_the_fixed_message(lab_db, league):
    _seed_opening(lab_db, league)
    rid = make_run(lab_db, BLENDED)
    with pytest.raises(BacktestError):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4)
    lab_db.expire_all()
    row = lab_db.get(LabRun, rid)
    assert row.status == "failed" and row.error == "too few games with an opening line"


def test_unknown_adapter_and_empty_adapter_result_fail_with_fixed_messages(lab_db, league):
    snapshot = dict(adapters._ADAPTERS)
    try:
        rid = make_run(lab_db)
        adapters._ADAPTERS.pop(("nfl", "game"))
        with pytest.raises(BacktestError):
            spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=4)
        lab_db.expire_all()
        assert lab_db.get(LabRun, rid).status == "failed"
        assert lab_db.get(LabRun, rid).error == "this sport and target are not available"

        import pandas as pd

        class Empty:
            sport, entity, min_train_rows = "nfl", "game", 4

            def load(self, db, spec, first_test, **kw):
                return adapters.AdapterData(rows=pd.DataFrame(), features=pd.DataFrame())

        adapters.register_adapter(Empty())
        rid2 = make_run(lab_db)
        with pytest.raises(BacktestError):
            spec_backtest.run_spec_backtest(lab_db, rid2, min_train_rows=4)
        lab_db.expire_all()
        assert lab_db.get(LabRun, rid2).status == "failed"
        assert lab_db.get(LabRun, rid2).error == "no completed games in the test period"
    finally:
        adapters._ADAPTERS.clear()
        adapters._ADAPTERS.update(snapshot)


# ---- player targets: benchmark baselines, prop lines and the blended filter (plan 15.1-19) ---------------------

PLAYER_RAW = {"sport": "nba", "target": "player_stat", "stat": "pts", "variant": "performance",
              "features": ["pl_stat_l5", "pl_stat_l10"], "model_type": "ridge", "first_test_season": 2021}
BLENDED_RAW = dict(PLAYER_RAW, variant="blended", features=["pl_stat_l5", "pl_prop_line"])


def _spy_fit_columns(monkeypatch):
    seen = []
    real = spec_backtest.build_pipeline

    def spy(*args, **kwargs):
        pipe = real(*args, **kwargs)
        orig = pipe.fit

        def fit(X, y, *a, **k):
            seen.append(list(X.columns))
            return orig(X, y, *a, **k)
        pipe.fit = fit
        return pipe
    monkeypatch.setattr(spec_backtest, "build_pipeline", spy)
    return seen


def test_player_run_has_the_prior_mean_and_closing_line_baselines_on_their_own_rows(lab_db):
    from tests.lab._player_helpers import seed_lines, seed_player_league
    league = seed_player_league(lab_db, "nba")
    seed_lines(lab_db, league, "player_points", every=3)
    rid, row = run(lab_db, make_run(lab_db, PLAYER_RAW), min_train_rows=50)
    m = row.metrics_json
    base = m["metrics"]["baselines"]
    assert {"train_mean", "bench_prior_mean_l10", "bench_prop_line_closing"} <= set(base)
    assert "market" not in base
    vs = m["metrics"]["vs_baseline"]
    assert vs["bench_prior_mean_l10"]["n_common"] == m["n_predictions"]   # every kept row has 5+ prior games
    n_line = vs["bench_prop_line_closing"]["n_common"]
    assert 0 < n_line < m["n_predictions"]
    assert m["lines_share"] == pytest.approx(n_line / m["n_predictions"], abs=0.02)
    assert m["bench_coverage"]["bench_prop_line_closing"]["n"] == n_line
    stored = [p for p in preds(lab_db, rid) if p.extra_json]
    assert len(stored) == n_line      # the closing line rides along for grading, only where it exists


def test_a_player_run_without_any_lines_reports_empty_line_comparisons(lab_db):
    from tests.lab._player_helpers import seed_player_league
    seed_player_league(lab_db, "nba")
    rid, row = run(lab_db, make_run(lab_db, PLAYER_RAW), min_train_rows=50)
    m = row.metrics_json
    assert m["metrics"]["vs_baseline"]["bench_prop_line_closing"] is None
    assert m["metrics"]["baselines"]["bench_prop_line_closing"] is None
    assert m["lines_share"] == 0.0
    assert m["metrics"]["vs_baseline"]["bench_prior_mean_l10"]["n_common"] == m["n_predictions"]


def test_the_fitted_frame_columns_equal_exactly_the_spec_feature_list(lab_db, monkeypatch):
    from tests.lab._player_helpers import seed_player_league
    seed_player_league(lab_db, "nba")
    seen = _spy_fit_columns(monkeypatch)
    spec = validate_spec(PLAYER_RAW)
    run(lab_db, make_run(lab_db, PLAYER_RAW), min_train_rows=50)
    assert seen and all(cols == list(spec.features) for cols in seen)   # bench columns never reach the model


def test_closing_prop_line_is_never_a_feature(lab_db, monkeypatch):
    from src.lab.players import adapter as player_adapter
    from tests.lab._player_helpers import seed_lines, seed_player_league
    league = seed_player_league(lab_db, "nba")
    seed_lines(lab_db, league, "player_points", every=1)
    spec = validate_spec(BLENDED_RAW)
    data = player_adapter.PlayerStatAdapter("nba").load(lab_db, spec, 2021, min_train_rows=50)
    assert list(data.features.columns) == list(spec.features)
    with_line = data.features["pl_prop_line"].notna().to_numpy()
    assert with_line.sum() > 1000
    y = data.rows["y"].to_numpy()
    open_line, closing = y - 1 + 0.5, y + 0.5   # what seed_lines stored at the open and at the close
    got = data.features["pl_prop_line"].to_numpy()
    assert np.allclose(got[with_line], open_line[with_line])
    assert not np.any(np.isclose(got[with_line], closing[with_line]))
    assert np.allclose(data.rows["bench_prop_line_closing"].to_numpy()[with_line], closing[with_line])
    seen = _spy_fit_columns(monkeypatch)
    run(lab_db, make_run(lab_db, BLENDED_RAW), min_train_rows=50)
    assert seen and all(cols == list(spec.features) for cols in seen)


def test_a_blended_player_run_keeps_only_rows_with_a_line_and_reports_coverage(lab_db):
    from tests.lab._player_helpers import seed_lines, seed_player_league
    league = seed_player_league(lab_db, "nba")
    n = seed_lines(lab_db, league, "player_points", every=2)
    assert n > 1000
    rid, row = run(lab_db, make_run(lab_db, BLENDED_RAW), min_train_rows=50)
    assert row.status == "done"
    cov = row.metrics_json["player_coverage"]
    assert cov["n_rows_with_prop_line"] <= n and cov["n_rows_with_prop_line"] < cov["n_rows_total"]
    assert 0 < cov["share"] < 1
    assert all(p.extra_json for p in preds(lab_db, rid))   # every kept row has a line, hence a closing line too


def test_a_blended_player_run_needs_one_hundred_rows_with_a_line(lab_db):
    from tests.lab._player_helpers import seed_lines, seed_player_league
    league = seed_player_league(lab_db, "nba")
    seed_lines(lab_db, league, "player_points", every=500)
    rid = make_run(lab_db, BLENDED_RAW)
    with pytest.raises(BacktestError, match="too few player games with a prop line"):
        spec_backtest.run_spec_backtest(lab_db, rid, min_train_rows=50)
    lab_db.expire_all()
    assert lab_db.get(LabRun, rid).error == "too few player games with a prop line"


def test_a_missing_line_is_never_filled_from_a_later_quote(lab_db):
    from src.lab.players import adapter as player_adapter
    from tests.lab._player_helpers import add_prop_history, seed_player_league
    from datetime import timedelta, timezone
    league = seed_player_league(lab_db, "nba")
    g = league.games[-1]
    name = next(n for (n, e) in league.pgs if e == g["espn_id"] and not league.pgs[(n, e)].did_not_play)
    tip = g["tip"].replace(tzinfo=timezone.utc)
    add_prop_history(lab_db, "nba", g["espn_id"], name, "player_points", 22.5, tip + timedelta(minutes=5))
    lab_db.commit()   # a quote stamped after tip-off is not a pregame line
    spec = validate_spec(BLENDED_RAW)
    data = player_adapter.PlayerStatAdapter("nba").load(lab_db, spec, 2021, min_train_rows=50)
    assert data.features["pl_prop_line"].isna().all()
