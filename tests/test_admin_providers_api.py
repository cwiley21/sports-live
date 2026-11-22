"""Admin provider health and job retry API (11-20 Task 2)."""
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import main
from src.config import settings
from src.jobs import health
from src.models import ProviderHealth, ProviderHealthEvent, ProviderJob
from tests import providers_fixture
from tests._admin_helpers import HDR, add_user, bearer, make_engine_session, override_db

KEY = "SECRETKEY1234567890"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    _, Session = make_engine_session()
    db = Session()
    admin = add_user(db, "boss", ["admin"])
    get_db = override_db(main.app, Session)
    yield db, TestClient(main.app), {**HDR, **bearer(db, admin)}
    main.app.dependency_overrides.pop(get_db, None)
    db.close()


def _job(db, status="failed", attempts=1, max_attempts=3, cursor=None, provider="espn",
         job_type="t", partition="", error=None):
    job = ProviderJob(provider=provider, job_type=job_type, partition_key=partition, status=status,
                      attempts=attempts, max_attempts=max_attempts, run_after=datetime.utcnow(),
                      cursor_json=json.dumps(cursor) if cursor else None, last_error=error)
    db.add(job)
    db.commit()
    return job


def test_provider_rows_and_states(env):
    db, client, h = env
    body = client.get("/admin/providers", headers=h).json()
    keys = [p["provider"] for p in body["providers"]]
    assert keys[0] == "espn" and "odds_api" in keys and keys[1:] == sorted(keys[1:])
    espn = body["providers"][0]
    assert espn["enabled"] is True and espn["budget"] is None and espn["failures_24h"] == 0
    odds = next(p for p in body["providers"] if p["provider"] == "odds_api")
    assert odds["configured"] is False or settings.odds_api_key
    assert set(odds["budget"]) == {"used", "cap", "reported"} and odds["budget"]["reported"] is False
    assert odds["budget"]["used"] is None
    restore = providers_fixture.install()
    try:
        again = client.get("/admin/providers", headers=h).json()["providers"]
        assert {"fixture_a", "fixture_b"} <= {p["provider"] for p in again}
    finally:
        restore()


def test_last_error_redacted_and_clipped(env, monkeypatch):
    db, client, h = env
    monkeypatch.setattr(settings, "odds_api_key", KEY)
    monkeypatch.setattr(settings, "provider_error_max_chars", 1000)
    health.record_failure(db, "espn", "t", "boom apiKey=" + KEY + " " + "x" * 400)
    db.commit()
    _job(db, error="job failed with " + KEY + " " + "y" * 300)
    body = client.get("/admin/providers", headers=h).json()
    espn = body["providers"][0]
    assert espn["failures_24h"] == 1 and 0 < len(espn["last_error"]) <= 200
    assert KEY not in json.dumps(body)
    assert len(body["jobs"][0]["last_error"]) <= 200


def test_job_display_status_mapping(env):
    db, client, h = env
    _job(db, status="queued", job_type="a")
    _job(db, status="running", job_type="b")
    _job(db, status="failed", attempts=3, job_type="c")
    _job(db, status="failed", attempts=1, cursor={"page": 2}, job_type="d")
    _job(db, status="failed", attempts=1, job_type="e", provider="gone_provider")
    _job(db, status="succeeded", job_type="f")
    body = client.get("/admin/providers", headers=h).json()
    by = {j["job_type"]: j for j in body["jobs"]}
    assert set(by) == {"a", "b", "c", "d", "e"}
    assert [by[k]["status"] for k in "abcde"] == ["queued", "running", "exhausted", "resumable", "failed"]
    assert [by[k]["can_retry"] for k in "abcde"] == [False, False, True, True, True]
    assert by["d"]["cursor_label"] == '{"page":2}' and by["a"]["cursor_label"] is None
    assert by["e"]["provider_label"] == "gone_provider" and by["a"]["provider_label"] == "ESPN"
    assert [j["can_retry"] for j in body["jobs"]][:3] == [True, True, True]  # failed rows first
    assert body["providers"][0]["jobs_needing_attention"] == 2


def test_retry_idempotent_second_call_409(env):
    db, client, h = env
    job = _job(db)
    r = client.post(f"/admin/jobs/{job.id}/retry", headers=h)
    assert r.status_code == 200 and r.json() == {"id": job.id, "status": "queued"}
    again = client.post(f"/admin/jobs/{job.id}/retry", headers=h)
    assert again.status_code == 409 and again.json()["error"] == "already_queued"
    ok = _job(db, status="succeeded", job_type="z")
    assert client.post(f"/admin/jobs/{ok.id}/retry", headers=h).status_code == 409


def test_retry_keeps_cursor(env):
    db, client, h = env
    job = _job(db, attempts=3, cursor={"page": 4}, error="old")
    assert client.post(f"/admin/jobs/{job.id}/retry", headers=h).status_code == 200
    db.expire_all()
    row = db.get(ProviderJob, job.id)
    assert row.status == "queued" and row.attempts == 0 and json.loads(row.cursor_json) == {"page": 4}


def test_retry_unknown_404(env):
    _, client, h = env
    r = client.post("/admin/jobs/9999/retry", headers=h)
    assert r.status_code == 404 and r.json()["error"] == "not_found"


def test_providers_endpoint_is_read_only_no_network(env):
    db, client, h = env
    _job(db)
    health.record_failure(db, "espn", "t", "x")
    db.commit()
    counts = lambda: [db.query(m).count() for m in (ProviderJob, ProviderHealth, ProviderHealthEvent)]
    before = counts()
    db.expire_all()
    assert client.get("/admin/providers", headers=h).status_code == 200
    assert counts() == before
