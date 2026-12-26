"""Analyst runs API (plan 15.1-18): create, queue, supervised child, visibility matrix, limits, catalog."""
import asyncio
import json

import pytest
from sqlalchemy import func, select

from src.config.settings import settings
from src.lab import jobs as lab_jobs
from src.lab import runs as lab_runs
from src.lab import spec as lab_spec
from src.lab import worker
from src.lab.spec import validate_spec
from src.jobs.registry import FetchedUnit
from src.models import LabRun, LabRunPrediction, ModelVersion, ProviderJob
from tests._admin_helpers import HDR, add_user, bearer
from tests.lab._league import seed_league

RAW = {"sport": "nfl", "target": "home_win", "variant": "performance", "features": ["elo_diff", "rest_diff"],
       "first_test_season": 2024, "model_type": "logistic"}


@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)  # anonymous means 401
    users = {"plain": add_user(lab_db, "plain_u"), "analyst": add_user(lab_db, "analyst_u", ["analyst"]),
             "other": add_user(lab_db, "other_u", ["analyst"]), "admin": add_user(lab_db, "admin_u", ["admin"])}
    auth = {name: bearer(lab_db, user) for name, user in users.items()}
    return lab_db, lab_client, users, auth


def seed_run(db, owner, visibility="private", status="queued", metrics=None, raw=None):
    spec = validate_spec(raw or RAW)
    row = LabRun(kind="backtest", model_key=spec.model_key, spec_json=spec.canonical_dict(), spec_hash=spec.spec_hash,
                 status=status, created_by=f"user:{owner.id}", visibility=visibility, metrics_json=metrics,
                 time_limit_seconds=900)
    db.add(row)
    db.commit()
    return int(row.id)


def post(client, headers, body=None):
    return client.post("/lab/runs", json=body or {"spec": RAW}, headers={**headers, **HDR})


# ---- task 1: create, queue, child, read -----------------------------------------------------------------

def test_post_without_the_csrf_header_is_403_and_creates_nothing(env):
    db, client, users, auth = env
    r = client.post("/lab/runs", json={"spec": RAW}, headers=auth["analyst"])
    assert r.status_code == 403
    assert db.execute(select(func.count()).select_from(LabRun)).scalar() == 0
    assert db.execute(select(func.count()).select_from(ProviderJob)).scalar() == 0


def test_create_run_stores_the_row_and_queues_one_lab_run_job(env):
    db, client, users, auth = env
    r = post(client, auth["analyst"])
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "queued" and body["visibility"] == "private" and body["creator"] == "you"
    assert body["time_limit_seconds"] == 900 and body["results"] is None
    assert body["artifact_available"] is False and body["frozen_version_id"] is None
    assert r.headers["cache-control"] == "private" and "Authorization" in r.headers["vary"]
    db.expire_all()
    run = db.execute(select(LabRun)).scalar_one()
    spec = validate_spec(RAW)
    assert run.created_by == f"user:{users['analyst'].id}" and run.kind == "backtest" and run.status == "queued"
    assert run.spec_json == spec.canonical_dict() and run.spec_hash == spec.spec_hash
    job = db.execute(select(ProviderJob)).scalar_one()
    assert job.job_type == "lab_run" and job.max_attempts == 1 and job.provider is None
    assert job.partition_key == str(run.id) and run.job_id == job.id


def test_the_creator_comes_from_the_session_not_the_body(env):
    db, client, users, auth = env
    r = client.post("/lab/runs", json={"spec": RAW, "created_by": "user:1"}, headers={**auth["analyst"], **HDR})
    assert r.status_code == 422
    assert db.execute(select(func.count()).select_from(LabRun)).scalar() == 0


def test_invalid_spec_is_422_with_a_fixed_code_and_field(env):
    db, client, users, auth = env
    r = post(client, auth["analyst"], {"spec": dict(RAW, features=["elo_diff; drop table"])})
    assert r.status_code == 422
    assert r.json() == {"error": "invalid_spec", "code": "unknown_feature", "field": "features"}
    assert "drop table" not in r.text
    assert db.execute(select(func.count()).select_from(LabRun)).scalar() == 0


def test_a_disabled_lab_runner_refuses_new_runs_with_503(env, monkeypatch):
    """SRV-WR-06: with no Lab tick nothing would claim the job, so nothing is queued."""
    from src.config.settings import settings
    db, client, users, auth = env
    monkeypatch.setattr(settings, "lab_runner_enabled", False)
    r = post(client, auth["analyst"], {"spec": RAW})
    assert r.status_code == 503 and r.json() == {"error": "lab_runner_disabled", "code": "lab_runner_disabled"}
    assert db.execute(select(func.count()).select_from(LabRun)).scalar() == 0


def test_invalid_visibility_is_422(env):
    db, client, users, auth = env
    r = post(client, auth["analyst"], {"spec": RAW, "visibility": "team"})
    assert r.status_code == 422 and r.json() == {"error": "invalid_visibility", "code": "invalid_visibility"}
    assert db.execute(select(func.count()).select_from(LabRun)).scalar() == 0


def _ctx(partition, job_id=7):
    from datetime import datetime, timezone
    from src.jobs.registry import JobContext

    async def heartbeat():
        return None
    return JobContext(job_id=job_id, provider=None, job_type="lab_run", partition_key=partition, cursor={},
                      attempts=1, now=lambda: datetime.now(timezone.utc), owner="t", heartbeat_fn=heartbeat)


def test_handler_fetch_casts_the_partition_key_to_int_and_apply_needs_done(monkeypatch):
    calls = []

    async def fake(run_id, **kw):
        calls.append((run_id, kw))
        return "done"

    monkeypatch.setattr(lab_jobs, "run_spec_in_child", fake)
    unit = asyncio.run(lab_jobs.LabRunHandler().fetch(_ctx("12")))
    assert unit.payload == {"status": "done"} and calls[0][0] == 12 and isinstance(calls[0][0], int)
    assert calls[0][1]["job_id"] == 7
    for bad in ("12; ls", "1.5", "-3", "", "abc", "١٢"):
        with pytest.raises(ValueError):
            asyncio.run(lab_jobs.LabRunHandler().fetch(_ctx(bad)))
    assert len(calls) == 1
    handler = lab_jobs.LabRunHandler()
    handler.apply(_ctx("1"), None, unit)
    for status in ("failed", "timeout"):
        with pytest.raises(ValueError):
            handler.apply(_ctx("1"), None, FetchedUnit(payload={"status": status}, next_cursor={}, done=True))


def test_spec_child_argv_is_a_list_whose_only_variable_element_is_the_int_run_id():
    cmd = worker._spec_child_command("41")
    assert isinstance(cmd, list) and cmd[1:] == ["-m", "src.lab.worker", "run", "41", "--child", "--supervised"]
    with pytest.raises(ValueError):
        worker._spec_child_command("41; rm -rf /")


def test_a_real_child_turns_a_queued_spec_run_into_a_done_run_and_the_artifact_never_leaves(env):
    db, client, users, auth = env
    seed_league(db)
    run_id = post(client, auth["analyst"]).json()["id"]
    status = asyncio.run(worker.run_spec_in_child(run_id, timeout=240, extra_args=["--min-train-rows", "4"]))
    assert status == "done"
    db.expire_all()
    run = db.get(LabRun, run_id)
    assert run.status == "done" and run.finished_at is not None
    assert db.execute(select(func.count()).select_from(LabRunPrediction)
                      .where(LabRunPrediction.run_id == run_id)).scalar() > 0
    assert run.progress_json and run.progress_json["folds_done"] >= 1
    r = client.get(f"/lab/runs/{run_id}", headers=auth["analyst"])
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "succeeded" and body["results"]["n_predictions"] > 0
    assert body["progress"]["folds_done"] >= 1

    def keys(value):
        if isinstance(value, dict):
            for k, v in value.items():
                yield k
                yield from keys(v)
        elif isinstance(value, list):
            for v in value:
                yield from keys(v)
    assert "artifact" not in set(keys(body))
    assert body["artifact_available"] == bool((run.metrics_json or {}).get("artifact"))


def test_artifact_key_is_removed_at_any_depth_and_availability_is_reported(env):
    db, client, users, auth = env
    metrics = {"n_predictions": 3, "artifact": {"w": [1]}, "artifact_note": None,
               "nested": {"deep": [{"artifact": 1, "keep": 2}]}}
    rid = seed_run(db, users["analyst"], status="done", metrics=metrics)
    body = client.get(f"/lab/runs/{rid}", headers=auth["analyst"]).json()
    assert body["artifact_available"] is True
    assert "artifact" not in json.dumps(body["results"]).replace("artifact_note", "")
    assert body["results"]["nested"]["deep"] == [{"keep": 2}]
    rid2 = seed_run(db, users["analyst"], status="done", metrics={"n_predictions": 1,
                                                                  "artifact_note": "not frozen: model too large"})
    body2 = client.get(f"/lab/runs/{rid2}", headers=auth["analyst"]).json()
    assert body2["artifact_available"] is False and body2["artifact_note"] == "not frozen: model too large"


def test_frozen_version_id_is_resolved_for_the_whole_list_with_one_query(env):
    db, client, users, auth = env
    ids = [seed_run(db, users["analyst"], status="done", metrics={"n_predictions": 1}) for _ in range(3)]
    db.add(ModelVersion(model_key="lab_x", variant="performance", sport="nfl", target="home_win", version=1,
                        backtest_run_id=ids[1], created_by="test"))
    db.commit()
    vid = db.execute(select(ModelVersion.id)).scalar_one()
    rows = {r["id"]: r for r in client.get("/lab/runs", headers=auth["analyst"]).json()["runs"]}
    assert rows[ids[1]]["frozen_version_id"] == vid
    assert rows[ids[0]]["frozen_version_id"] is None and rows[ids[2]]["frozen_version_id"] is None

    from sqlalchemy import event
    seen = []
    engine = db.get_bind()

    def count(conn, cursor, statement, *a):
        if "model_versions" in statement:
            seen.append(statement)
    event.listen(engine, "before_cursor_execute", count)
    try:
        lab_runs.frozen_version_ids(db, ids)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(seen) == 1


# ---- task 2: visibility, list, catalog, limits ---------------------------------------------------------

@pytest.mark.parametrize("viewer", ["admin", "owner", "other", "plain", "anon"])
@pytest.mark.parametrize("state", ["private", "public", "missing"])
def test_authorization_matrix_for_detail(env, viewer, state):
    db, client, users, auth = env
    ids = {"private": seed_run(db, users["analyst"], "private"), "public": seed_run(db, users["analyst"], "public"),
           "missing": 987654}
    headers = {} if viewer == "anon" else auth["analyst" if viewer == "owner" else viewer]
    r = client.get(f"/lab/runs/{ids[state]}", headers=headers)
    if viewer == "anon":
        assert r.status_code == 401
    elif viewer == "plain":
        assert r.status_code == 403
    elif state == "missing":
        assert r.status_code == 404
    elif viewer in ("admin", "owner"):
        assert r.status_code == 200 and r.json()["id"] == ids[state]
    else:  # another analyst
        assert r.status_code == (200 if state == "public" else 404)
    if r.status_code == 200:
        want = {"owner": "you", "admin": f"user:{users['analyst'].id}", "other": None}[viewer]
        assert r.json()["creator"] == want


@pytest.mark.parametrize("viewer", ["admin", "owner", "other", "plain", "anon"])
def test_authorization_matrix_for_list(env, viewer):
    db, client, users, auth = env
    private = seed_run(db, users["analyst"], "private")
    public = seed_run(db, users["analyst"], "public")
    headers = {} if viewer == "anon" else auth["analyst" if viewer == "owner" else viewer]
    r = client.get("/lab/runs", headers=headers)
    if viewer == "anon":
        assert r.status_code == 401
        return
    if viewer == "plain":
        assert r.status_code == 403
        return
    got = [x["id"] for x in r.json()["runs"]]
    assert got == ([public, private] if viewer in ("admin", "owner") else [public])  # newest first
    if viewer == "other":
        assert all(x["creator"] is None for x in r.json()["runs"])


def test_hidden_and_missing_runs_return_identical_404(env):
    db, client, users, auth = env
    hidden = seed_run(db, users["analyst"], "private")
    a = client.get(f"/lab/runs/{hidden}", headers=auth["other"])
    b = client.get("/lab/runs/987654", headers=auth["other"])
    assert a.status_code == b.status_code == 404
    assert a.content == b.content
    assert a.json() == {"error": "run_unavailable", "code": "run_unavailable"}
    assert a.headers["cache-control"] == "private" and "Authorization" in a.headers["vary"]   # SRV-WR-10
    assert dict(a.headers).get("content-length") == dict(b.headers).get("content-length")


def test_a_private_run_id_never_appears_in_another_analysts_list(env):
    db, client, users, auth = env
    private = seed_run(db, users["analyst"], "private")
    seed_run(db, users["analyst"], "public")
    mine = seed_run(db, users["other"], "private")
    body = client.get("/lab/runs", headers=auth["other"]).json()
    ids = {r["id"] for r in body["runs"]}
    assert private not in ids and mine in ids
    assert f'"id": {private}' not in json.dumps(body) and f"user:{users['analyst'].id}" not in json.dumps(body)


def test_list_is_capped_and_paged(env):
    db, client, users, auth = env
    ids = [seed_run(db, users["analyst"]) for _ in range(4)]
    r = client.get("/lab/runs?limit=2&offset=1", headers=auth["analyst"])
    assert [x["id"] for x in r.json()["runs"]] == [ids[2], ids[1]]
    assert client.get("/lab/runs?limit=51", headers=auth["analyst"]).status_code == 422


def test_non_api_runs_are_never_listed(env):
    db, client, users, auth = env
    spec = validate_spec(RAW)
    row = LabRun(kind="backtest", model_key="nfl_gw_matchup_perf", spec_json=spec.canonical_dict(), status="done",
                 created_by="cli")
    db.add(row)
    db.commit()
    assert client.get("/lab/runs", headers=auth["admin"]).json()["runs"] == []
    assert client.get(f"/lab/runs/{row.id}", headers=auth["admin"]).status_code == 404


def test_every_route_needs_the_analyst_role(env):
    db, client, users, auth = env
    for method, path in (("get", "/lab/runs"), ("get", "/lab/runs/1"), ("get", "/lab/catalog?sport=nfl&target=home_win&variant=performance")):
        assert getattr(client, method)(path).status_code == 401
        assert getattr(client, method)(path, headers=auth["plain"]).status_code == 403
    assert client.post("/lab/runs", json={"spec": RAW}, headers=HDR).status_code == 401
    assert client.post("/lab/runs", json={"spec": RAW}, headers={**auth["plain"], **HDR}).status_code == 403


def test_the_fourth_open_run_is_refused_with_429_and_creates_nothing(env):
    db, client, users, auth = env
    assert settings.lab_max_open_runs_per_user == 3
    for _ in range(3):
        assert post(client, auth["analyst"], {"spec": RAW, "visibility": "public"}).status_code == 201
    # the same spec three times gives three run rows; the queue keys each job on its run id
    assert db.execute(select(func.count()).select_from(LabRun)).scalar() == 3
    r = post(client, auth["analyst"])
    assert r.status_code == 429 and r.json() == {"error": "too_many_open_runs", "code": "too_many_open_runs"}
    assert db.execute(select(func.count()).select_from(LabRun)).scalar() == 3
    assert db.execute(select(func.count()).select_from(ProviderJob)).scalar() == 3
    # another analyst is unaffected, and finished runs do not count
    assert post(client, auth["other"]).status_code == 201
    db.execute(LabRun.__table__.update().where(LabRun.created_by == f"user:{users['analyst'].id}")
               .values(status="done"))
    db.commit()
    assert post(client, auth["analyst"]).status_code == 201


def test_catalog_equals_the_spec_module_output(env):
    db, client, users, auth = env
    r = client.get("/lab/catalog?sport=nfl&target=home_win&variant=performance", headers=auth["analyst"])
    assert r.status_code == 200
    body = r.json()
    assert body["features"] == lab_spec.catalog_for("nfl", "home_win", "performance") and body["features"]
    assert {"key", "label", "family", "sources", "available_rule", "uses_market", "min_season"} <= set(body["features"][0])
    assert body["model_types"] == list(lab_spec.allowed_model_types("home_win"))
    assert body["params"]["logistic"]["C"] == {"type": "float", "min": 0.001, "max": 100.0, "default": 1.0}
    assert body["seasons"] == {"first_test_min": 2018, "max": lab_spec.MAX_SEASON, "max_span": lab_spec.MAX_SPAN}
    assert body["limits"] == {"max_features": lab_spec.MAX_FEATURES}
    assert not any(f["uses_market"] for f in body["features"])
    assert r.headers["cache-control"] == "private"


@pytest.mark.parametrize("query,code", [
    ("sport=mlb&target=home_win&variant=performance", "unknown_sport"),
    ("sport=nfl&target=nope&variant=performance", "unknown_target"),
    ("sport=nfl&target=home_win&variant=weird", "unknown_variant"),
])
def test_catalog_invalid_combinations_are_422_with_the_spec_code(env, query, code):
    db, client, users, auth = env
    r = client.get(f"/lab/catalog?{query}", headers=auth["analyst"])
    assert r.status_code == 422 and r.json()["code"] == code


def test_catalog_player_target_lists_the_player_features_and_both_presets(env):
    db, client, users, auth = env
    r = client.get("/lab/catalog?sport=nba&target=player_stat&variant=performance", headers=auth["analyst"])
    assert r.status_code == 200
    body = r.json()
    assert body["features"] == lab_spec.catalog_for("nba", "player_stat", "performance")
    assert {f["key"] for f in body["features"]} == {
        "pl_stat_l5", "pl_stat_l10", "pl_stat_season", "pl_vol_l5", "pl_opp_allowed_l10", "pl_home",
        "pl_rest_days", "pl_min_l5", "pl_min_l10", "pl_rate_per_min_l10", "pl_usg_l10",
        "pl_opp_pace_l10", "pl_opp_allowed_per100_l10", "pl_b2b"}
    blended = client.get("/lab/catalog?sport=nfl&target=player_stat&variant=blended", headers=auth["analyst"])
    assert "pl_prop_line" in {f["key"] for f in blended.json()["features"]}
    ids = [p["id"] for p in body["presets"]]
    assert ids == ["nba_points_vs_prop_line", "nfl_game_total",
                   "nfl_game_total_v2", "nfl_game_margin_v1", "nba_player_props_lgbm"]
    for p in body["presets"]:
        assert set(p) == {"id", "name", "description", "spec"} and p["name"] and p["description"]
        lab_spec.validate_spec(p["spec"])


def test_catalog_target_unavailable_when_no_catalog_is_registered(env, monkeypatch):
    db, client, users, auth = env
    monkeypatch.delitem(lab_spec.ENTITY_CATALOGS, "player", raising=False)
    monkeypatch.setattr(lab_spec, "ensure_entity_catalog", lambda entity: None)
    r = client.get("/lab/catalog?sport=nfl&target=player_stat&variant=performance", headers=auth["analyst"])
    assert r.status_code == 422 and r.json()["code"] == "target_unavailable"


def test_the_nba_preset_created_through_the_api_runs_end_to_end(env):
    from src.lab import presets, spec_backtest
    from tests.lab._player_helpers import seed_lines, seed_player_league
    db, client, users, auth = env
    league = seed_player_league(db, "nba", seasons=(2021, 2022, 2023), steps=40)
    seed_lines(db, league, "player_points", every=5, only_season=2023)
    spec = next(p["spec"] for p in presets.list_presets() if p["id"] == "nba_points_vs_prop_line")
    r = post(client, auth["analyst"], {"spec": spec})
    assert r.status_code == 201
    run_id = r.json()["id"]
    # the supervised child is replaced by an inline call of the same entry point the child runs
    spec_backtest.run_spec_backtest(db, run_id, min_train_rows=50)
    db.expire_all()
    body = client.get(f"/lab/runs/{run_id}", headers=auth["analyst"]).json()
    assert body["status"] == "succeeded" and body["results"]["n_predictions"] > 0
    baselines = body["results"]["metrics"]["baselines"]
    assert baselines["bench_prior_mean_l10"] is not None and "bench_prop_line_closing" in baselines
    assert body["results"]["metrics"]["vs_baseline"]["bench_prop_line_closing"]["n_common"] > 0
    assert 0 < body["results"]["lines_share"] < 0.5
