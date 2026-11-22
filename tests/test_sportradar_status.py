"""Sportradar facts on the admin provider row (13-13)."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
from src.config import settings
from src.jobs import health
from src.models import AnalyticsValue
from tests._admin_helpers import HDR, add_user, bearer, make_engine_session, override_db

KEY = "SRFAKEKEY1234567890abcdef"
REJECT = "Sportradar rejected the key (HTTP 403)"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    monkeypatch.setattr(settings, "sportradar_api_key", None)
    monkeypatch.setattr(settings, "sportradar_trial_ends_on", None)
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 30)
    _, Session = make_engine_session()
    db = Session()
    users = {n: add_user(db, n, [n] if n != "user" else []) for n in ("admin", "analyst", "user")}
    get_db = override_db(main.app, Session)
    yield db, TestClient(main.app), {n: {**HDR, **bearer(db, u)} for n, u in users.items()}
    main.app.dependency_overrides.pop(get_db, None)
    db.close()


def _rows(client, h):
    resp = client.get("/admin/providers", headers=h["admin"])
    assert resp.status_code == 200
    return resp, {p["provider"]: p for p in resp.json()["providers"]}


def test_defaults_flag_off(env):
    db, client, h = env
    _, rows = _rows(client, h)
    sr = rows["sportradar"]
    assert sr["access_class"] == "restricted"
    assert sr["enabled"] is False and sr["configured"] is False
    assert sr["auth_rejected"] is False
    assert sr["budget"]["used"] == 0 and sr["budget"]["cap"] == 30
    assert sr["trial"]["purge_state"] == "none" and sr["trial"]["stored_count"] == 0


def test_other_rows_unchanged(env):
    db, client, h = env
    _, rows = _rows(client, h)
    assert rows["espn"]["access_class"] == "public"
    for key in ("espn", "nflverse", "odds_api"):
        assert "auth_rejected" not in rows[key] and "trial" not in rows[key]


def test_auth_rejected_and_redaction(env, monkeypatch):
    db, client, h = env
    monkeypatch.setattr(settings, "sportradar_api_key", KEY)
    t0 = datetime.utcnow() - timedelta(hours=2)
    health.record_failure(db, "sportradar", "fetch_analytics", f"{REJECT} api_key={KEY}", now=t0)
    db.commit()
    resp, rows = _rows(client, h)
    assert rows["sportradar"]["auth_rejected"] is True
    assert KEY not in resp.text
    health.record_success(db, "sportradar", "fetch_analytics", now=t0 + timedelta(hours=1))
    db.commit()
    resp, rows = _rows(client, h)
    assert rows["sportradar"]["auth_rejected"] is False
    assert KEY not in resp.text


def test_trial_with_stored_values(env, monkeypatch):
    db, client, h = env
    # trial.py counts days in UTC; local date.today() is a day behind on US evenings (failed 2026-11-13 CST)
    monkeypatch.setattr(settings, "sportradar_trial_ends_on",
                        datetime.now(timezone.utc).date() - timedelta(days=40))
    now = datetime.utcnow()
    db.add(AnalyticsValue(
        metric_key="m", calc_version=1, source_key="sportradar", sport="nba", entity_type="player",
        entity_key="e1", scope="season", period_key="2026", version=1, value_num=1.0,
        content_hash="h", fetched_at=now, available_at=now))
    db.commit()
    _, rows = _rows(client, h)
    trial = rows["sportradar"]["trial"]
    assert trial["purge_state"] == "overdue" and trial["stored_count"] == 1
    assert trial["days_to_purge"] == -10


def test_gate_unchanged(env):
    db, client, h = env
    assert client.get("/admin/providers", headers=HDR).status_code == 401
    assert client.get("/admin/providers", headers=h["user"]).status_code == 403
    assert client.get("/admin/providers", headers=h["analyst"]).status_code == 403
