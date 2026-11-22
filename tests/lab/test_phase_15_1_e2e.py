"""Phase 15.1 end to end: the first-wave NBA path and the analyst builder path, through the real routes.

Writes go through the routes (role and CSRF enforced); the background steps (backtest, live writer, grader, export
job) run in process, exactly as the worker would run them. Every response body a test reads is walked for the
forbidden keys `artifact` and `artifact_json`.
"""
import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from src.config import settings
from src.lab import backtest, exports, live, live_values, spec_backtest, versions
from src.lab.export_datasets import PROVENANCE_COLUMNS
from src.lab.nba import live as nba_live
from src.models import (GameOddsHistory, LabExport, LabRun, LivePrediction, LivePredictionGrade, LiveValueGrade,
                        LiveValuePrediction, ModelPublication, ModelVersion)
from tests._admin_helpers import HDR, add_user, bearer
from tests.lab._league import seed_league
from tests.lab._live_helpers import E1, E2, G1, G2, MIN_TRAIN, WEEK3 as K_NFL, history_odds, minutes_before, prepare_league
from tests.lab._nba_helpers import add_nba_game, seed_nba_seasons

NBA_KEY = "nba_gw_logit_perf"
NBA_K_NAIVE = datetime(2026, 1, 10, 0, 0)
NBA_K = NBA_K_NAIVE.replace(tzinfo=timezone.utc)
NBA_E1, NBA_E2 = "9001", "9002"
NFL_RAW = {"sport": "nfl", "target": "home_win", "variant": "performance", "features": ["elo_diff", "rest_diff"],
           "first_test_season": 2024, "model_type": "logistic"}
MARGIN_RAW = {**NFL_RAW, "target": "home_margin", "model_type": "ridge"}
FORBIDDEN_KEYS = {"artifact", "artifact_json"}


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def _clean(response):
    """Assert a JSON response body carries no artifact key at any depth; return the response."""
    if "json" in response.headers.get("content-type", ""):
        found = FORBIDDEN_KEYS & set(_keys(response.json()))
        assert not found, f"forbidden key(s) {found} in a response body"
    return response


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    users = {"plain": add_user(lab_db, "plain_u"), "analyst": add_user(lab_db, "analyst_u", ["analyst"]),
             "other": add_user(lab_db, "other_u", ["analyst"]), "admin": add_user(lab_db, "admin_u", ["admin"])}
    auth = {name: bearer(lab_db, user) for name, user in users.items()}
    return lab_db, lab_client, users, auth


def at(minutes, kickoff=K_NFL):
    return minutes_before(kickoff, minutes)


def _count(db, model):
    db.expire_all()
    return db.execute(select(func.count()).select_from(model)).scalar()


# ------------------------------------------------------------------------------------------ NBA first-wave path

def test_nba_default_model_to_public_provisional_card(env):
    db, client, users, auth = env
    seed_nba_seasons(db, (2025, 2026))
    add_nba_game(db, NBA_E1, 2026, NBA_K_NAIVE, "201", "202")
    add_nba_game(db, NBA_E2, 2026, NBA_K_NAIVE, "203", "204")
    db.commit()

    # 1. the default NBA model is backtested (the worker's job, run in process)
    rid = backtest.run_backtest(db, NBA_KEY, first_test_season=2026, min_train_rows=100)
    db.expire_all()
    run = db.get(LabRun, rid)
    assert run.status == "done" and (run.metrics_json or {}).get("n_predictions", 0) >= 100

    # 2. freeze: refused for the wrong roles and without the CSRF header, then done by an admin
    path = f"/lab/models/{NBA_KEY}/freeze"
    assert client.post(path, headers=HDR).status_code == 401
    for name in ("plain", "analyst"):
        assert client.post(path, headers={**auth[name], **HDR}).status_code == 403
    r = client.post(path, headers=auth["admin"])
    assert r.status_code == 403 and r.json()["error"] == "csrf_header_required"
    assert _count(db, ModelVersion) == 0
    r = _clean(client.post(path, headers={**auth["admin"], **HDR}))
    assert r.status_code == 200
    vid = r.json()["id"]
    assert r.json()["model_key"] == NBA_KEY and _count(db, ModelVersion) == 1

    # 3. live write: only after a fresh price exists, between T-60 and T-20
    for espn in (NBA_E1, NBA_E2):
        db.add(GameOddsHistory(game_id=espn, sport="nba", home_ml_odds=-150, away_ml_odds=130, source="test",
                               content_hash=f"{espn}-e2e", fetched_at=(NBA_K - timedelta(minutes=70)).replace(tzinfo=None)))
    db.commit()
    counts = nba_live.write_nba_live_predictions(db, NBA_K - timedelta(minutes=30), min_train_rows=100,
                                                 elapsed_clock=lambda: 0.0)
    assert counts["written"] == 2, counts
    again = nba_live.write_nba_live_predictions(db, NBA_K - timedelta(minutes=29), min_train_rows=100,
                                                elapsed_clock=lambda: 0.0)
    assert again["written"] == 0                                                  # insert-only, one row per game
    assert _count(db, LivePrediction) == 2

    # 4. grade after the result
    assert nba_live.grade_nba_live_predictions(db, NBA_K + timedelta(hours=4))["graded"] == 0   # not final yet
    db.execute(text("UPDATE games SET completed = true, state = 'post', home_score = 110, away_score = 100 "
                    "WHERE espn_id = :e AND sport = 'nba'"), {"e": NBA_E1})
    db.commit()
    assert nba_live.grade_nba_live_predictions(db, NBA_K + timedelta(hours=4))["graded"] == 1
    assert _count(db, LivePredictionGrade) == 1

    # 5. provisional publish: the gate allows it on the backtest, and each write is guarded
    pub = f"/lab/model-versions/{vid}/publish"
    assert client.post(pub, headers=HDR).status_code == 401
    for name in ("plain", "analyst"):
        assert client.post(pub, headers={**auth[name], **HDR}).status_code == 403
    assert client.post(pub, headers=auth["admin"]).status_code == 403
    assert _count(db, ModelPublication) == 0
    r = _clean(client.post(pub, headers={**auth["admin"], **HDR}))
    assert r.status_code == 200, r.text
    assert r.json()["mode"] == "provisional" and r.json()["gate"]["ok"] is True
    assert _count(db, ModelPublication) == 1

    # 6. the public NBA route shows the card with the provisional label and no secrets
    r = _clean(client.get(f"/analytics/nba/games/{NBA_E2}/models"))
    assert r.status_code == 200 and r.json()["state"] == "ok", r.text
    record = r.json()["models"][0]["record"]
    assert record["label"] == "Provisional, backtest record only" and record["mode"] == "provisional"
    assert not ({"features_json", "fit_json", "spec_json", "recipe_json", "gate_json", "created_by",
                 "published_by"} & set(_keys(r.json())))


# ------------------------------------------------------------------------------------------ analyst builder path

def _analyst_run(client, auth, raw, who="analyst"):
    r = _clean(client.post("/lab/runs", json={"spec": raw}, headers={**auth[who], **HDR}))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _run_inline(db, run_id):
    """What the supervised child does for a queued run, in process."""
    spec_backtest.run_spec_backtest(db, run_id, min_train_rows=4)
    db.expire_all()
    assert db.get(LabRun, run_id).status == "done"


def test_analyst_run_to_frozen_builder_version_to_live_prediction(env):
    db, client, users, auth = env
    prepare_league(db)

    # create: roles and CSRF enforced, nothing written by refused calls
    body = {"spec": NFL_RAW}
    assert client.post("/lab/runs", json=body, headers=HDR).status_code == 401
    assert client.post("/lab/runs", json=body, headers={**auth["plain"], **HDR}).status_code == 403
    assert client.post("/lab/runs", json=body, headers=auth["analyst"]).status_code == 403
    assert _count(db, LabRun) == 0
    rid = _analyst_run(client, auth, NFL_RAW)
    assert _count(db, LabRun) == 1
    _run_inline(db, rid)

    # visibility: another analyst gets the same 404 as for a missing id; the owner and an admin read it
    hidden = client.get(f"/lab/runs/{rid}", headers=auth["other"])
    missing = client.get("/lab/runs/987654", headers=auth["other"])
    assert hidden.status_code == missing.status_code == 404 and hidden.content == missing.content
    assert _clean(client.get(f"/lab/runs/{rid}", headers=auth["analyst"])).status_code == 200
    detail = _clean(client.get(f"/lab/runs/{rid}", headers=auth["admin"]))
    assert detail.status_code == 200 and detail.json()["artifact_available"] is True

    # freeze: admin only, CSRF required, once
    path = f"/lab/runs/{rid}/freeze"
    assert client.post(path, headers=HDR).status_code == 401
    assert client.post(path, headers={**auth["analyst"], **HDR}).status_code == 403
    assert client.post(path, headers=auth["admin"]).status_code == 403
    assert _count(db, ModelVersion) == 0
    r = _clean(client.post(path, headers={**auth["admin"], **HDR}))
    assert r.status_code == 200 and r.json()["backtest_run_id"] == rid
    version_id = r.json()["id"]
    assert client.post(path, headers={**auth["admin"], **HDR}).status_code == 409
    assert _count(db, ModelVersion) == 1

    # live write with the frozen artifact: the stored probability is the replayed artifact probability
    history_odds(db, E1, at(70))
    history_odds(db, E2, at(70))
    counts = live.write_live_predictions(db, at(30), min_train_rows=MIN_TRAIN, elapsed_clock=lambda: 0.0)
    assert counts["written"] == 2 and counts["skipped_spec_mismatch"] == 0, counts
    version = db.get(ModelVersion, version_id)
    from src.lab.pregame.build import LEAD_MINUTES, build_pregame_features
    feats, _ = build_pregame_features(db, game_ids=[G1, G2], feature_keys=list(NFL_RAW["features"]),
                                      include_market=False, fit_missing=False, lead_minutes=LEAD_MINUTES)
    db.rollback()
    replay = live.artifact_probabilities(version.artifact_json, feats, [G1, G2])
    rows = {p.game_id: p for p in db.execute(select(LivePrediction).where(
        LivePrediction.model_version_id == version_id)).scalars()}
    assert set(rows) == {G1, G2}
    for gid in (G1, G2):
        assert abs(rows[gid].p_home - replay[gid]) <= 1e-9
    assert live.write_live_predictions(db, at(29), min_train_rows=MIN_TRAIN, elapsed_clock=lambda: 0.0)["written"] == 0

    # grade after the result
    db.execute(text("UPDATE games SET completed = true, state = 'post', home_score = 24, away_score = 17 "
                    "WHERE espn_id = :e AND sport = 'nfl'"), {"e": E1})
    db.commit()
    assert live.grade_live_predictions(db, K_NFL + timedelta(hours=5))["graded"] == 1
    assert _count(db, LivePredictionGrade) == 1

    # the admin list carries the builder version with a gate and no artifact anywhere
    listing = _clean(client.get("/lab/model-versions", headers=auth["admin"]))
    assert listing.status_code == 200
    mine = [v for v in listing.json()["versions"] if v["id"] == version_id]
    assert len(mine) == 1 and mine[0]["gate"] is not None and mine[0]["track"]["n"] == 1


def test_typed_version_scores_but_cannot_publish(env):
    db, client, users, auth = env
    prepare_league(db)
    rid = _analyst_run(client, auth, MARGIN_RAW)
    _run_inline(db, rid)
    r = _clean(client.post(f"/lab/runs/{rid}/freeze", headers={**auth["admin"], **HDR}))
    assert r.status_code == 200
    vid = r.json()["id"]

    for espn in (E1, E2):
        db.add(GameOddsHistory(game_id=espn, sport="nfl", spread=-3.5, total=45.5, source="test",
                               content_hash=f"{espn}-typed", fetched_at=at(70).replace(tzinfo=None)))
    db.commit()
    counts = live_values.write_live_value_predictions(db, at(30), sport="nfl", elapsed_clock=lambda: 0.0)
    assert counts["written"] == 2 and counts["skipped_spec_mismatch"] == 0, counts
    assert _count(db, LiveValuePrediction) == 2

    db.execute(text("UPDATE games SET completed = true, state = 'post', home_score = 24, away_score = 17 "
                    "WHERE espn_id = :e AND sport = 'nfl'"), {"e": E1})
    db.commit()
    assert live_values.grade_live_value_predictions(db, K_NFL + timedelta(hours=5), sport="nfl")["graded"] == 1
    assert _count(db, LiveValueGrade) == 1

    pub = f"/lab/model-versions/{vid}/publish"
    assert client.post(pub, headers=HDR).status_code == 401
    assert client.post(pub, headers={**auth["analyst"], **HDR}).status_code == 403
    assert client.post(pub, headers=auth["admin"]).status_code == 403
    r = _clean(client.post(pub, headers={**auth["admin"], **HDR}))
    assert r.status_code == 409 and r.json()["error"]["error"] == "gate_not_met"
    assert _count(db, ModelPublication) == 0


# ------------------------------------------------------------------------------------------ exports

def test_export_round_trip(env, pg_db_engine, monkeypatch, tmp_path):
    db, client, users, auth = env
    seed_league(db)
    monkeypatch.setattr(settings, "export_dir", str(tmp_path / "exports"))
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    body = {"dataset": "games", "filters": {}}

    # refused writes create nothing
    assert client.post("/lab/exports", json=body, headers=HDR).status_code == 401
    assert client.post("/lab/exports", json=body, headers={**auth["plain"], **HDR}).status_code == 403
    assert client.post("/lab/exports", json=body, headers=auth["analyst"]).status_code == 403
    assert _count(db, LabExport) == 0

    # inline: the CSV streams back with the provenance columns
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 1000)
    r = client.post("/lab/exports", json=body, headers={**auth["analyst"], **HDR})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    header = next(csv.reader(io.StringIO(r.content.decode("utf-8"))))
    assert list(PROVENANCE_COLUMNS) == header[-len(PROVENANCE_COLUMNS):]

    # queued: the limit patched to 1 sends it through the job
    monkeypatch.setattr(settings, "lab_export_inline_max_rows", 1)
    r = _clean(client.post("/lab/exports", json=body, headers={**auth["analyst"], **HDR}))
    assert r.status_code == 202 and r.json()["status"] == "queued"
    export_id = r.json()["id"]
    assert exports.run_export_job(factory, export_id) == "done"
    db.expire_all()
    done = _clean(client.get(f"/lab/exports/{export_id}", headers=auth["analyst"]))
    assert done.json()["status"] == "done" and done.json()["download_url"] == f"/lab/exports/{export_id}/download"
    got = client.get(done.json()["download_url"], headers=auth["analyst"])
    assert got.status_code == 200
    rows = list(csv.reader(io.StringIO(got.content.decode("utf-8"))))
    assert rows[0][-len(PROVENANCE_COLUMNS):] == list(PROVENANCE_COLUMNS) and len(rows) == 13

    # another analyst's download is the same 404 as for a missing export
    other = client.get(done.json()["download_url"], headers=auth["other"])
    absent = client.get("/lab/exports/987654/download", headers=auth["other"])
    assert other.status_code == absent.status_code == 404 and other.content == absent.content
