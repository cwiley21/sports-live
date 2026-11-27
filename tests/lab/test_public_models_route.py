"""GET /analytics/nfl/games/{espn_game_id}/models: public, read-only, fixed field set (D-16, D-17, D-18, decision 5)."""
import pytest

from src.config.settings import settings
from src.lab import publish as publishing
from tests.lab._league import seed_league
from tests.lab._live_helpers import (E1, G1, done_backtest, good_rows, insert_prediction, insert_grade, make_version,
                                     published_version, synthetic_graded)

MATCHUP, BLEND, LOGIT_WX = "nfl_gw_matchup_perf", "nfl_gw_blended", "nfl_gw_logit_wx_perf"
URL = "/analytics/nfl/games/{}/models"
MODEL_KEYS = {"model_key", "display_name", "variant", "version", "uses_weather", "label", "track", "record", "p_home",
              "pred_margin", "market_prob", "edge_pp", "created_at", "grade"}
TRACK_KEYS = {"n", "accuracy", "accuracy_ci", "brier_skill", "ci_lo", "ci_hi", "skill_ci_includes_zero", "text"}
FORBIDDEN = {"features_json", "fit_json", "spec_json", "recipe_json", "spec_hash", "values", "coefficients",
             "features", "training_window_json", "gate_json", "published_by", "created_by",
             "artifact_json", "artifact", "checksum", "model_string", "payload", "preprocess"}


@pytest.fixture
def env(lab_db, lab_client):
    seed_league(lab_db)
    return lab_db, lab_client


def _keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _keys(v)


def test_state_goes_no_model_yet_then_pending_then_ok(env):
    db, client = env
    r = client.get(URL.format(E1))                                       # anonymous: no auth header at all
    assert r.status_code == 200 and r.json() == {"state": "no_model_yet", "models": []}

    vid = published_version(db, MATCHUP)
    r = client.get(URL.format(E1))
    assert r.status_code == 200 and r.json()["state"] == "pending"

    insert_prediction(db, vid, G1, 0.64, market_prob=0.58)
    db.commit()
    body = client.get(URL.format(E1)).json()
    assert body["state"] == "ok"
    m = body["models"][0]
    assert m["p_home"] == pytest.approx(0.64) and m["market_prob"] == pytest.approx(0.58)
    assert m["edge_pp"] == pytest.approx(6.0) and m["grade"] is None and m["created_at"]
    assert m["track"]["n"] == 50

    # once the game is graded the grade shows up
    pid = db.execute(__import__("sqlalchemy").text("SELECT id FROM live_predictions WHERE game_id = :g"),
                     {"g": G1}).scalar_one()
    insert_grade(db, pid, 1, 0.64, 0.58)
    db.commit()
    grade = client.get(URL.format(E1)).json()["models"][0]["grade"]
    assert grade["home_won"] == 1 and grade["brier"] == pytest.approx((0.64 - 1) ** 2)


def test_pending_lists_every_published_model_with_label_and_track_and_null_game_fields(env):
    db, client = env
    published_version(db, MATCHUP)
    published_version(db, BLEND)
    body = client.get(URL.format(E1)).json()
    assert body["state"] == "pending" and len(body["models"]) == 2
    for m in body["models"]:
        assert set(m) == MODEL_KEYS
        assert m["model_key"] and m["label"] and m["track"]["n"] == 50
        for field in ("p_home", "pred_margin", "market_prob", "edge_pp", "created_at", "grade"):
            assert m[field] is None, field


def test_both_variants_are_listed_and_the_performance_variant_comes_first(env):
    db, client = env
    published_version(db, BLEND)
    published_version(db, MATCHUP)
    models = client.get(URL.format(E1)).json()["models"]
    assert [m["variant"] for m in models] == ["performance", "blended"]
    assert [m["model_key"] for m in models] == [MATCHUP, BLEND]


def test_label_text_for_no_record_and_for_a_record(env, monkeypatch):
    db, client = env
    monkeypatch.setattr(settings, "lab_publish_min_predictions", 0)     # let a version publish with n = 0
    vid = make_version(db, BLEND)
    publishing.publish(db, vid, actor="user:1")
    label = client.get(URL.format(E1)).json()["models"][0]["label"]
    assert label == "Blended with opening line v1 - building live record"
    monkeypatch.setattr(settings, "lab_publish_min_predictions", 50)
    published_version(db, MATCHUP)
    labels = {m["model_key"]: m["label"] for m in client.get(URL.format(E1)).json()["models"]}
    assert labels[MATCHUP] == "Matchup ratings v1 - 100% winners over 50 games"


def test_a_retired_version_disappears_and_the_newest_version_of_a_key_wins(env):
    db, client = env
    v1 = published_version(db, MATCHUP, 1)
    v2 = published_version(db, MATCHUP, 2)
    models = client.get(URL.format(E1)).json()["models"]
    assert [m["version"] for m in models] == [2]
    publishing.retire(db, v2, actor="user:1")
    assert [m["version"] for m in client.get(URL.format(E1)).json()["models"]] == [1]
    publishing.retire(db, v1, actor="user:1")
    assert client.get(URL.format(E1)).json() == {"state": "no_model_yet", "models": []}


def test_uses_weather_flags_the_weather_model_only(env):
    db, client = env
    published_version(db, MATCHUP)
    published_version(db, LOGIT_WX)
    flags = {m["model_key"]: m["uses_weather"] for m in client.get(URL.format(E1)).json()["models"]}
    assert flags == {MATCHUP: False, LOGIT_WX: True}


def test_payload_has_none_of_the_forbidden_keys(env):
    db, client = env
    vid = published_version(db, MATCHUP)
    insert_prediction(db, vid, G1, 0.6, market_prob=0.55, fit_json={"coefficients": [1.0]})
    db.commit()
    for state_body in (client.get(URL.format(E1)).json(),):
        assert not (set(_keys(state_body)) & FORBIDDEN)
        assert set(state_body["models"][0]) == MODEL_KEYS
        assert set(state_body["models"][0]["track"]) == TRACK_KEYS
    assert "fit_json" not in client.get(URL.format(E1)).text and "features_json" not in client.get(URL.format(E1)).text


def test_no_nflverse_match_returns_no_model_yet(env):
    """Decision 5 = A: an ESPN game with no nflverse_games.espn match is a 200 no_model_yet, never a 404."""
    db, client = env
    vid = published_version(db, MATCHUP)
    insert_prediction(db, vid, G1, 0.6, market_prob=0.55)               # a prediction exists for the MATCHED game
    db.commit()
    unmatched = client.get(URL.format("401999999"))                      # a preseason / unmatched ESPN id
    assert unmatched.status_code == 200
    assert unmatched.json() == {"state": "no_model_yet", "models": []}
    matched = client.get(URL.format(E1)).json()                          # resolved via nflverse_games.espn
    assert matched["state"] == "ok" and matched["models"][0]["p_home"] == pytest.approx(0.6)


def test_the_live_row_is_found_by_the_nflverse_id_not_the_espn_id(env):
    """A row stored under the ESPN id (the wrong key) must never be returned."""
    db, client = env
    vid = published_version(db, MATCHUP)
    insert_prediction(db, vid, E1, 0.9)                                  # keyed by ESPN id: wrong
    db.commit()
    assert client.get(URL.format(E1)).json()["state"] == "pending"


def test_invalid_game_id_pattern_is_rejected_and_headers_are_set(env):
    db, client = env
    for bad in ("a" * 41, "bad%20id", "x;y"):
        assert client.get(URL.format(bad)).status_code == 422
    r = client.get(URL.format(E1))
    assert r.headers["cache-control"] == "public, max-age=60"
    assert r.headers["vary"].startswith("Authorization, Cookie")   # the CORS layer may append Origin


# ----------------------------------------------------------------------- provisional record (Phase 15.1 plan 01)

LABEL = "Provisional, backtest record only"
RECORD_KEYS = {"mode", "label", "threshold", "n_graded", "backtest", "disclosure"}
BACKTEST_KEYS = {"first_season", "last_season", "n_predictions", "accuracy", "accuracy_ci", "brier",
                 "skill_vs_market", "skill_ci", "n_common", "market_compared"}


def _provisional(db, key=MATCHUP, rows=None):
    vid = make_version(db, key)
    done_backtest(db, key)
    synthetic_graded(db, vid, good_rows(3) if rows is None else rows, prefix=f"PV{vid}")
    publishing.publish(db, vid, actor="user:1")
    return vid


def test_a_provisional_model_is_labelled_and_shows_the_stored_backtest(env):
    db, client = env
    _provisional(db)
    r = client.get(URL.format(E1))
    m = r.json()["models"][0]
    assert set(m) == MODEL_KEYS and set(m["record"]) == RECORD_KEYS
    assert m["record"]["mode"] == "provisional" and m["record"]["label"] == LABEL
    assert m["label"].endswith(LABEL) and m["record"]["n_graded"] == 3 and m["record"]["threshold"] == 50
    assert set(m["record"]["backtest"]) == BACKTEST_KEYS
    assert m["record"]["backtest"]["n_predictions"] == 500 and m["record"]["backtest"]["first_season"] == 2019
    assert m["record"]["backtest"]["market_compared"] is True
    assert not (set(_keys(r.json())) & FORBIDDEN)


def test_the_label_switches_to_live_by_itself_at_the_minimum(env):
    db, client = env
    vid = _provisional(db)
    synthetic_graded(db, vid, good_rows(47), prefix="MORE")
    m = client.get(URL.format(E1)).json()["models"][0]
    assert m["record"]["mode"] == "live" and m["record"]["backtest"] is None and m["record"]["label"] is None
    assert m["label"] == "Matchup ratings v1 - 100% winners over 50 games" and m["record"]["n_graded"] == 50


def test_a_provisional_model_with_a_failed_interval_is_hidden_before_the_job_retires_it(env):
    db, client = env
    vid = _provisional(db)
    synthetic_graded(db, vid, [(i % 2, 0.9 if i % 2 == 0 else 0.1, 0.5) for i in range(10)], prefix="BAD")
    assert client.get(URL.format(E1)).json() == {"state": "no_model_yet", "models": []}
    assert publishing.active_publication(db, vid) is not None            # not yet retired: the grader does that


def test_an_nba_version_never_appears_on_the_nfl_route(env):
    db, client = env
    published_version(db, MATCHUP)
    nba = make_version(db, BLEND, sport="nba")
    synthetic_graded(db, nba, good_rows(), prefix="NBA")
    publishing.publish(db, nba, actor="user:1")
    assert publishing.active_publication(db, nba) is not None
    keys = [m["model_key"] for m in client.get(URL.format(E1)).json()["models"]]
    assert keys == [MATCHUP]


def test_a_published_builder_version_shows_its_derived_name_and_no_internals(env):
    from src.lab import versions
    from src.models import LabRun
    from tests.lab._builder_helpers import done_spec_run
    from tests.lab._live_helpers import default_backtest_metrics
    db, client = env
    row = versions.freeze_run(db, done_spec_run(db), actor="user:1")
    run = db.get(LabRun, row.backtest_run_id)
    run.metrics_json = default_backtest_metrics()          # a healthy stored backtest for the provisional gate
    db.commit()
    synthetic_graded(db, row.id, good_rows(3), prefix=f"BLD{row.id}")
    publishing.publish(db, row.id, actor="user:1")
    r = client.get(URL.format(E1))
    m = r.json()["models"][0]
    assert set(m) == MODEL_KEYS and m["display_name"] == "Analyst logistic model (NFL)"
    assert m["model_key"] == row.model_key and m["uses_weather"] is False
    assert m["record"]["mode"] == "provisional" and m["record"]["n_graded"] == 3
    assert not (set(_keys(r.json())) & FORBIDDEN)
    for text in ("checksum", "model_string", "artifact", "coefficients", "spec_json"):
        assert text not in r.text
