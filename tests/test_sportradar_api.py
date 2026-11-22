"""Role-gated Sportradar preview route (13-12 Task 2)."""
import json
from datetime import datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.analytics import registry
from src.analytics.metrics import nba_sportradar
from src.analytics.store import AnalyticsValueIn, write_value
from src.api.sportradar import router
from src.config import settings
from src.providers.sportradar import teams
from tests._admin_helpers import add_user, bearer, make_engine_session, override_db

KEY = "FAKEKEY1234567890"


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    state = registry.snapshot_state()
    registry._metrics.clear()
    registry._loaded = True
    nba_sportradar.register()
    _, Session = make_engine_session()
    db = Session()
    app = FastAPI()
    app.include_router(router)
    override_db(app, Session)
    when = datetime.utcnow() - timedelta(hours=2)
    for i, e in enumerate(sorted(teams.all_espn_ids())[:6]):
        write_value(db, AnalyticsValueIn(
            metric_key="team_net_rating", source_key="sportradar", sport="nba", entity_type="team",
            entity_key=f"espn:{e}", scope="season", period_key="2026", value_num=float(i), sample_size=30,
            fetched_at=when, available_at=when, source_ref="https://api.sportradar.com/x?api_key=" + KEY,
            job_id=3))
    db.commit()
    users = {
        "none": add_user(db, "plain"), "analyst": add_user(db, "ana", ["analyst"]),
        "admin": add_user(db, "boss", ["admin"]),
    }
    hdr = {k: bearer(db, u) for k, u in users.items()}
    yield TestClient(app), hdr
    db.close()
    registry.restore_state(state)


def test_roles(env):
    c, h = env
    assert c.get("/sportradar/preview").status_code == 401
    assert c.get("/sportradar/preview", headers=h["none"]).status_code == 403
    assert c.get("/sportradar/preview", headers=h["analyst"]).status_code == 200
    assert c.get("/sportradar/preview", headers=h["admin"]).status_code == 200


def test_admin_notes_only_for_admin(env, monkeypatch):
    c, h = env
    assert "admin_notes" not in c.get("/sportradar/preview", headers=h["analyst"]).json()
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    notes = c.get("/sportradar/preview", headers=h["admin"]).json()["admin_notes"]
    assert notes == {"unlinked_count": 0, "key_rejected": False, "provider_enabled": False}


@pytest.mark.parametrize("qs", ["entity_type=game", "period_key=26", "period_key=2026:reg",
                                "metric_key=nope", "q=" + "x" * 61, "limit=0", "limit=201", "offset=-1"])
def test_validation_422(env, qs):
    c, h = env
    assert c.get(f"/sportradar/preview?{qs}", headers=h["admin"]).status_code == 422


def test_headers_and_no_leaks_flag_off(env, monkeypatch):
    c, h = env
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    r = c.get("/sportradar/preview", headers=h["analyst"])
    assert r.status_code == 200 and len(r.json()["rows"]) == 6
    assert r.headers["cache-control"] == "private"
    assert "Authorization" in r.headers["vary"] and "Cookie" in r.headers["vary"]
    text = json.dumps(r.json()).lower()
    for bad in ("source_key", "source_ref", "job_id", "http", "api.sportradar.com", KEY.lower(),
                "budget", "trial", "purge"):
        assert bad not in text
    adm = c.get("/sportradar/preview", headers=h["admin"]).json()
    assert adm["admin_notes"]["provider_enabled"] is False and len(adm["rows"]) == 6
