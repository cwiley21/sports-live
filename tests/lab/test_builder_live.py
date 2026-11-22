"""Frozen builder (analyst) versions in the NFL and NBA live writers (plan 15.1-21).

A builder version replays its stored artifact on the features built at as_of; it never refits (A-10). The
timing, price and insert-only rules are the writers' own and are re-run here against a builder version.
"""
import copy
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from sqlalchemy import select

from src.lab import live, predict, serialize, spec_backtest, versions
from src.lab.nba import live as nba_live
from src.lab.nba.features import build_nba_features
from src.lab.pipelines import build_pipeline
from src.lab.pregame.build import LEAD_MINUTES, build_pregame_features
from src.lab.spec import validate_spec
from src.models import LabRun, ModelVersion
from tests.lab._builder_helpers import NFL_RAW, done_spec_run
from tests.lab._live_helpers import (E1, E2, G1, G2, MIN_TRAIN, WEEK3 as K, history_odds, live_rows,
                                     minutes_before, prepare_league)
from tests.lab._nba_helpers import add_nba_game, seed_nba_seasons


def at(minutes):
    return minutes_before(K, minutes)


def run_nfl(db, now, **kw):
    return live.write_live_predictions(db, now, min_train_rows=MIN_TRAIN, elapsed_clock=lambda: 0.0, **kw)


@pytest.fixture
def world(lab_db):
    prepare_league(lab_db)
    return lab_db


@pytest.fixture
def final_fits(monkeypatch):
    """Every pipeline the engine fits on the whole history (the run's final fit is the last one)."""
    fits = []
    real = spec_backtest.build_pipeline

    def build(*a, **k):
        pipe = real(*a, **k)
        real_fit = pipe.fit

        def fit(X, y, *args, **kw):
            fits.append({"pipe": pipe, "X": X.copy()})
            return real_fit(X, y, *args, **kw)

        pipe.fit = fit
        return pipe

    monkeypatch.setattr(spec_backtest, "build_pipeline", build)
    return fits


def live_features(db, keys):
    feats, _ = build_pregame_features(db, game_ids=[G1, G2], feature_keys=keys, include_market=False,
                                      fit_missing=False, lead_minutes=LEAD_MINUTES)
    db.rollback()
    return feats


def frozen(db, raw=None):
    rid = done_spec_run(db, raw)
    return rid, versions.freeze_run(db, rid, actor="user:1")


# ---------------------------------------------------------------------------------------- NFL replay

@pytest.mark.parametrize("model_type,params,tol", [
    ("logistic", {}, 1e-9),
    ("lightgbm", {"n_estimators": 20, "min_child_samples": 5}, 1e-7),
])
def test_nfl_builder_version_replays_the_original_pipeline_probability(world, final_fits, model_type, params, tol):
    raw = {**NFL_RAW, "model_type": model_type, "params": params}
    rid, version = frozen(world, raw)
    pipe = final_fits[-1]["pipe"]
    history_odds(world, E1, at(70))
    history_odds(world, E2, at(70))
    counts = run_nfl(world, at(30))
    assert counts["written"] == 2 and counts["skipped_spec_mismatch"] == 0, counts
    feats = live_features(world, list(raw["features"]))
    cols = version.artifact_json["features"]
    expected = pipe.predict_proba(feats.reindex([G1, G2])[cols].astype(float))[:, 1]
    rows = {r["game_id"]: r for r in live_rows(world, version.id)}
    assert abs(rows[G1]["p_home"] - expected[0]) <= tol and abs(rows[G2]["p_home"] - expected[1]) <= tol
    fit = rows[G1]["fit_json"]
    assert fit == {"kind": "artifact", "model_type": model_type, "checksum": version.artifact_json["checksum"],
                   "spec_hash": version.spec_hash, "format_version": 1}
    assert rows[G1]["features_json"]["as_of"] == (K - timedelta(minutes=60)).isoformat()
    assert set(rows[G1]["features_json"]["values"]) == set(raw["features"])
    again = run_nfl(world, at(29))                                             # insert-only, one row per game
    assert again["due"] == 0 and again["written"] == 0 and len(live_rows(world, version.id)) == 2


def test_nfl_builder_version_follows_the_writers_timing_and_price_rules(world):
    _rid, version = frozen(world)
    assert run_nfl(world, at(61))["due"] == 0 and live_rows(world) == []             # nothing before T-60
    counts = run_nfl(world, at(30))                                                  # no price yet: deferred
    assert counts["deferred_waiting_odds"] == 2 and counts["written"] == 0
    counts = run_nfl(world, at(19))                                                  # hard cutoff: written, no market
    assert counts["written"] == 2 and counts["written_at_cutoff"] == 2
    assert all(r["market_prob"] is None for r in live_rows(world, version.id))
    assert run_nfl(world, K)["written"] == 0                                         # never at kickoff


def _insert_builder_version(db, run_id, *, artifact=None, spec_hash=None, spec_json=None, version=2):
    run = db.get(LabRun, run_id)
    spec = validate_spec(run.spec_json)
    row = ModelVersion(model_key=spec.model_key, variant=spec.variant, sport=spec.sport, target=spec.target,
                       version=version, spec_json=spec_json or spec.canonical_dict(),
                       spec_hash=spec_hash or spec.spec_hash, recipe_json={}, training_window_json={},
                       artifact_json=artifact, backtest_run_id=None, created_by="user:1")
    db.add(row)
    db.commit()
    return row.id


def test_a_tampered_artifact_writes_nothing_and_counts_a_spec_mismatch(world):
    rid = done_spec_run(world)
    bad = copy.deepcopy(world.get(LabRun, rid).metrics_json["artifact"])
    bad["checksum"] = "0" * 64
    vid = _insert_builder_version(world, rid, artifact=bad)
    history_odds(world, E1, at(70))
    history_odds(world, E2, at(70))
    counts = run_nfl(world, at(30))
    assert counts["written"] == 0 and counts["skipped_spec_mismatch"] == 2 and live_rows(world, vid) == []


def test_a_missing_artifact_or_a_changed_spec_hash_is_a_spec_mismatch(world):
    rid = done_spec_run(world)
    no_artifact = _insert_builder_version(world, rid, artifact=None)
    counts = run_nfl(world, at(30))
    assert counts["written"] == 0 and live_rows(world, no_artifact) == []
    good = world.get(LabRun, rid).metrics_json["artifact"]
    stale = _insert_builder_version(world, rid, artifact=good, spec_hash="a" * 64, version=3)
    counts = run_nfl(world, at(19))
    assert counts["skipped_spec_mismatch"] >= 1 and live_rows(world, stale) == []


def test_a_non_win_probability_builder_version_is_skipped_as_unsupported(world):
    raw = {**NFL_RAW, "target": "home_margin", "model_type": "ridge"}
    spec = validate_spec(raw)
    row = ModelVersion(model_key=spec.model_key, variant=spec.variant, sport="nfl", target="home_margin", version=1,
                       spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash, recipe_json={},
                       training_window_json={}, artifact_json=None, created_by="user:1")
    world.add(row)
    world.commit()
    history_odds(world, E1, at(70))
    counts = run_nfl(world, at(30))
    assert counts["skipped_unsupported_target"] == 1 and counts["written"] == 0 and live_rows(world) == []


def test_both_writers_count_unsupported_targets():
    assert "skipped_unsupported_target" in live._COUNT_KEYS
    assert "skipped_unsupported_target" in nba_live._COUNT_KEYS


def test_the_artifact_is_loaded_only_for_versions_with_a_due_game(world, monkeypatch):
    frozen(world)
    seen = []
    real = live.load_artifacts
    monkeypatch.setattr(live, "load_artifacts", lambda db, b: (seen.append(sorted(b)), real(db, b))[1])
    run_nfl(world, at(90))                                                             # nothing due: no load
    assert seen == []
    history_odds(world, E1, at(70))
    run_nfl(world, at(30))
    assert len(seen) == 1


# ---------------------------------------------------------------------------------------------- NBA

NBA_RAW = {"sport": "nba", "target": "home_win", "variant": "performance",
           "features": ["nba_elo_diff", "nba_rest_diff"], "first_test_season": 2026, "model_type": "logistic"}
NK_NAIVE = datetime(2026, 1, 10, 0, 0)
NK = NK_NAIVE.replace(tzinfo=timezone.utc)
N1, N2 = "9001", "9002"


@pytest.fixture
def nba_world(lab_db):
    seed_nba_seasons(lab_db, (2025, 2026))
    add_nba_game(lab_db, N1, 2026, NK_NAIVE, "201", "202")
    add_nba_game(lab_db, N2, 2026, NK_NAIVE, "203", "204")
    lab_db.commit()
    return lab_db


def _nba_builder_version(db):
    """A frozen NBA builder version whose model is fit here directly (the original pipeline is returned)."""
    from sqlalchemy import text
    spec = validate_spec(NBA_RAW)
    keys = list(spec.features)
    rows = db.execute(text("SELECT espn_id, home_score, away_score FROM games WHERE sport='nba' AND season_type=2 "
                           "AND completed IS TRUE AND home_score IS NOT NULL AND home_score <> away_score")).fetchall()
    ids = [r.espn_id for r in rows]
    y = np.array([1 if r.home_score > r.away_score else 0 for r in rows])
    feats, _ = build_nba_features(db, game_ids=ids, feature_keys=keys)
    db.rollback()
    X = feats.reindex(ids)[keys].astype(float).reset_index(drop=True)
    pipe = build_pipeline("logistic", dict(spec.params), "binary")
    pipe.fit(X, y)
    env = serialize.build_artifact(pipe, "logistic", "binary", keys, len(ids), spec.spec_hash)
    row = ModelVersion(model_key=spec.model_key, variant=spec.variant, sport="nba", target="home_win", version=1,
                       spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash, recipe_json={},
                       training_window_json={}, artifact_json=env, created_by="user:1")
    db.add(row)
    db.commit()
    return row.id, pipe, keys, env


def run_nba(db, now, **kw):
    return nba_live.write_nba_live_predictions(db, now, min_train_rows=100, elapsed_clock=lambda: 0.0, **kw)


def test_nba_builder_version_replays_the_original_pipeline_probability(nba_world):
    from tests.lab.test_nba_live_writer import fresh
    vid, pipe, keys, env = _nba_builder_version(nba_world)
    fresh(nba_world, N1, N2)
    counts = run_nba(nba_world, NK - timedelta(minutes=30))
    assert counts["written"] == 2 and counts["skipped_spec_mismatch"] == 0, counts
    feats, _ = build_nba_features(nba_world, game_ids=[N1, N2], feature_keys=keys)
    nba_world.rollback()
    expected = pipe.predict_proba(feats.reindex([N1, N2])[keys].astype(float))[:, 1]
    rows = {r["game_id"]: r for r in live_rows(nba_world, vid)}
    assert abs(rows[N1]["p_home"] - expected[0]) <= 1e-9 and abs(rows[N2]["p_home"] - expected[1]) <= 1e-9
    assert rows[N1]["fit_json"]["kind"] == "artifact" and rows[N1]["fit_json"]["checksum"] == env["checksum"]
    assert rows[N1]["features_json"]["as_of"] == (NK - timedelta(minutes=60)).isoformat()
    again = run_nba(nba_world, NK - timedelta(minutes=29))
    assert again["written"] == 0 and len(live_rows(nba_world, vid)) == 2


def test_nba_tampered_artifact_and_unsupported_target_write_nothing(nba_world):
    from tests.lab.test_nba_live_writer import fresh
    vid, _pipe, _keys, env = _nba_builder_version(nba_world)
    bad = copy.deepcopy(env)
    bad["payload"]["intercept"] = 5.0                                    # checksum no longer matches
    spec = validate_spec(NBA_RAW)
    other = ModelVersion(model_key=spec.model_key, variant="performance", sport="nba", target="home_win",
                         version=2, spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash, recipe_json={},
                         training_window_json={}, artifact_json=bad, created_by="user:1")
    margin = validate_spec({**NBA_RAW, "target": "home_margin", "model_type": "ridge"})
    unsupported = ModelVersion(model_key=margin.model_key, variant="performance", sport="nba",
                               target="home_margin", version=1, spec_json=margin.canonical_dict(),
                               spec_hash=margin.spec_hash, recipe_json={}, training_window_json={},
                               artifact_json=None, created_by="user:1")
    nba_world.add_all([other, unsupported])
    nba_world.commit()
    fresh(nba_world, N1, N2)
    counts = run_nba(nba_world, NK - timedelta(minutes=30))
    assert counts["written"] == 2 and counts["skipped_spec_mismatch"] == 2        # only the good version wrote
    assert counts["skipped_unsupported_target"] == 1
    assert live_rows(nba_world, other.id) == [] and live_rows(nba_world, unsupported.id) == []


# ------------------------------------------------------------------------------------ the helpers

def test_display_name_and_weather_helpers():
    spec = {"sport": "nfl", "model_type": "ridge", "features": ["wx_temp", "elo_diff"]}
    assert versions.display_name("lab_0123456789abcdef", spec) == "Analyst ridge model (NFL)"
    assert versions.display_name("lab_0123456789abcdef") == "lab_0123456789abcdef"
    assert versions.display_name("nfl_gw_logit_perf") == "Logistic win model"
    assert versions.display_name("nfl_gw_logit_perf", spec) == "Logistic win model"
    assert versions.display_name("other_key", spec) == "other_key"
    from src.api.lab_public import _uses_weather
    assert _uses_weather(ModelVersion(model_key="lab_x", spec_json=spec)) is True
    assert _uses_weather(ModelVersion(model_key="lab_x", spec_json={**spec, "features": ["elo_diff"]})) is False
    assert _uses_weather(ModelVersion(model_key="nfl_gw_logit_wx_perf", spec_json={})) is True


# ------------------------------------------------------------------ admin list of builder versions

def test_the_admin_list_shows_builder_versions_with_name_and_gate_and_no_artifact(lab_db, lab_client, monkeypatch):
    from src.config import settings
    from tests._admin_helpers import add_user, bearer
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    prepare_league(lab_db)
    _rid, version = frozen(lab_db)
    auth = bearer(lab_db, add_user(lab_db, "analyst_b", ["analyst"]))
    r = lab_client.get("/lab/model-versions", headers=auth)
    assert r.status_code == 200
    item = [v for v in r.json()["versions"] if v["id"] == version.id][0]
    assert item["display_name"] == "Analyst logistic model (NFL)" and item["gate"]["ok"] is False

    def keys(o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield k
                yield from keys(v)
        elif isinstance(o, list):
            for v in o:
                yield from keys(v)
    assert not ({"artifact", "artifact_json", "checksum", "payload", "model_string", "coefficients"} & set(keys(r.json())))
    assert "checksum" not in r.text
