"""Freezing an exact analyst run into an insert-only version with its artifact (plan 15.1-21, task 1)."""
import json
import threading

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from src.config import settings
from src.lab import versions
from src.models import LabRun, ModelVersion
from tests._admin_helpers import HDR, add_user, bearer
from tests.lab._builder_helpers import NFL_RAW, done_spec_run
from tests.lab._league import seed_league


@pytest.fixture
def league(lab_db):
    return seed_league(lab_db)


def _keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v)


def test_freeze_stores_spec_hash_run_link_and_the_runs_artifact(lab_db, league):
    rid = done_spec_run(lab_db)
    run = lab_db.get(LabRun, rid)
    row = versions.freeze_run(lab_db, rid, actor="user:7")
    assert row.version == 1 and row.model_key == run.model_key and row.model_key.startswith("lab_")
    assert row.backtest_run_id == rid and row.spec_hash == run.spec_hash and row.created_by == "user:7"
    assert row.artifact_json["checksum"] == run.metrics_json["artifact"]["checksum"]
    assert row.artifact_json == run.metrics_json["artifact"]
    assert row.sport == "nfl" and row.target == "home_win" and row.variant == "performance"
    assert row.spec_json == run.spec_json
    assert row.training_window_json["n_train"] == run.metrics_json["artifact"]["n_train"]
    assert "never silently refit" in row.training_window_json["policy"]


def test_a_second_freeze_of_the_same_run_is_refused_and_writes_nothing(lab_db, league):
    rid = done_spec_run(lab_db)
    versions.freeze_run(lab_db, rid, actor="user:7")
    with pytest.raises(versions.AlreadyFrozen):
        versions.freeze_run(lab_db, rid, actor="user:7")
    assert len(lab_db.execute(select(ModelVersion)).scalars().all()) == 1


def test_a_second_run_of_the_same_spec_gets_the_next_version(lab_db, league):
    first = done_spec_run(lab_db)
    second = done_spec_run(lab_db)
    a = versions.freeze_run(lab_db, first, actor="user:7")
    b = versions.freeze_run(lab_db, second, actor="user:7")
    assert (a.version, b.version) == (1, 2) and a.model_key == b.model_key


def test_a_frozen_version_cannot_be_updated(lab_db, league):
    row = versions.freeze_run(lab_db, done_spec_run(lab_db), actor="user:7")
    for statement in ("UPDATE model_versions SET created_by = 'someone else'", "DELETE FROM model_versions"):
        with pytest.raises(DBAPIError, match="append-only"):
            with lab_db.begin_nested():
                lab_db.execute(text(statement))
    assert lab_db.get(ModelVersion, row.id).artifact_json["checksum"]


def _mutate(db, rid, **fields):
    run = db.get(LabRun, rid)
    for k, v in fields.items():
        setattr(run, k, v)
    db.commit()


def test_refusal_codes(lab_db, league):
    with pytest.raises(versions.RunNotFound):
        versions.freeze_run(lab_db, 999_999, actor="user:7")

    queued = done_spec_run(lab_db)
    _mutate(lab_db, queued, status="queued")
    with pytest.raises(versions.RunNotDone) as e:
        versions.freeze_run(lab_db, queued, actor="user:7")
    assert e.value.code == "run_not_done"

    bad_spec = done_spec_run(lab_db)
    _mutate(lab_db, bad_spec, spec_json={**NFL_RAW, "features": ["elo_diff", "not_a_feature"]})
    with pytest.raises(versions.SpecInvalid):
        versions.freeze_run(lab_db, bad_spec, actor="user:7")

    bad_hash = done_spec_run(lab_db)
    _mutate(lab_db, bad_hash, spec_hash="f" * 64)
    with pytest.raises(versions.SpecInvalid):
        versions.freeze_run(lab_db, bad_hash, actor="user:7")

    no_artifact = done_spec_run(lab_db)
    metrics = {k: v for k, v in lab_db.get(LabRun, no_artifact).metrics_json.items() if k != "artifact"}
    _mutate(lab_db, no_artifact, metrics_json=metrics)
    with pytest.raises(versions.ArtifactMissing):
        versions.freeze_run(lab_db, no_artifact, actor="user:7")

    tampered = done_spec_run(lab_db)
    metrics = json.loads(json.dumps(lab_db.get(LabRun, tampered).metrics_json))
    metrics["artifact"]["payload"]["intercept"] = 9.0
    _mutate(lab_db, tampered, metrics_json=metrics)
    with pytest.raises(versions.ArtifactInvalid):
        versions.freeze_run(lab_db, tampered, actor="user:7")

    assert lab_db.execute(select(ModelVersion)).first() is None


def test_racing_freezes_of_one_model_key_are_resolved_by_the_version_number(lab_db, league, pg_db_engine):
    first, second = done_spec_run(lab_db), done_spec_run(lab_db)
    factory = sessionmaker(bind=pg_db_engine, expire_on_commit=False)
    # Both sessions read max(version) = 0 before either inserts: the unique key then picks one winner.
    barrier = threading.Barrier(2, timeout=10)
    results = {}

    def work(name, rid):
        s = factory()
        try:
            orig_execute = s.execute

            def execute(stmt, *a, **k):
                out = orig_execute(stmt, *a, **k)
                if "max(model_versions.version)" in str(stmt):
                    barrier.wait()
                return out
            s.execute = execute
            results[name] = versions.freeze_run(s, rid, actor="user:7").version
        except Exception as exc:  # noqa: BLE001
            results[name] = type(exc).__name__
        finally:
            s.close()

    threads = [threading.Thread(target=work, args=(n, r)) for n, r in (("a", first), ("b", second))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(map(str, results.values())) == ["1", "FreezeConflict"], results


# --------------------------------------------------------------------------- the route

@pytest.fixture
def env(lab_db, lab_client, monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    users = {"plain": add_user(lab_db, "plain_u"), "analyst": add_user(lab_db, "analyst_u", ["analyst"]),
             "admin": add_user(lab_db, "admin_u", ["admin"])}
    auth = {name: bearer(lab_db, user) for name, user in users.items()}
    return lab_db, lab_client, users, auth


def test_route_role_and_csrf_matrix_writes_nothing(env, league):
    db, client, users, auth = env
    rid = done_spec_run(db)
    path = f"/lab/runs/{rid}/freeze"
    assert client.post(path, headers=HDR).status_code == 401
    for name in ("plain", "analyst"):
        assert client.post(path, headers={**auth[name], **HDR}).status_code == 403
    r = client.post(path, headers=auth["admin"])
    assert r.status_code == 403 and r.json()["error"] == "csrf_header_required"
    assert db.execute(select(ModelVersion)).first() is None


def test_route_freezes_once_and_hides_the_artifact(env, league):
    db, client, users, auth = env
    admin = {**auth["admin"], **HDR}
    rid = done_spec_run(db)
    r = client.post(f"/lab/runs/{rid}/freeze", headers=admin)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["backtest_run_id"] == rid and body["version"] == 1 and body["created_by"] == f"user:{users['admin'].id}"
    assert set(body) == {"id", "model_key", "version", "spec_hash", "created_by", "backtest_run_id"}
    r = client.post(f"/lab/runs/{rid}/freeze", headers=admin)
    assert r.status_code == 409 and r.json()["error"] == "already_frozen"
    assert client.post("/lab/runs/999999/freeze", headers=admin).status_code == 404
    db.expire_all()
    assert len(db.execute(select(ModelVersion)).scalars().all()) == 1
    listing = client.get("/lab/model-versions", headers=auth["analyst"])
    assert listing.status_code == 200
    forbidden = {"artifact", "artifact_json", "checksum", "payload", "preprocess", "model_string", "coefficients"}
    assert not forbidden & set(_keys(listing.json())) and not forbidden & set(_keys(body))
    assert listing.json()["versions"][0]["model_key"] == body["model_key"]
