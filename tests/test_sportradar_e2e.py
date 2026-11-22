"""Offline end-to-end Sportradar scenarios: import, visibility, degradation, purge (13-16). No network."""
import asyncio
import json
import logging
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from src.analytics import registry as analytics_registry
from src.analytics.metrics import nba_sportradar
from src.analytics.read import read_metric
from src.config.settings import settings
from src.core.database import get_db
from src.jobs import budget
from src.jobs import registry as job_registry
from src.jobs import runner
from src.models import AnalyticsValue, ProviderHealth, ProviderJob
from src.providers import registry as provider_registry
from src.providers.sportradar.http import AUTH_REJECTED_PREFIX
from src.sportradar import jobs as sr_jobs
from src.sportradar import scheduling
from src.sportradar.preview import build_preview
from src.sportradar.purge import purge_sportradar_data
from tests._admin_helpers import add_user, bearer
from tests.sportradar_fixture_provider import REFERENCES, install_sportradar_fixtures
from tests.test_sportradar_jobs import make_factory

T0 = datetime(2026, 11, 12, 12, 0, 0)
LATER = T0 + timedelta(days=1)
KEY = "FAKE-SECRET-0123456789abcdef"
SEASON = "season:2026:REG"


def set_flags(monkeypatch, enabled, key):
    monkeypatch.setattr(settings, "sportradar_enabled", enabled)
    monkeypatch.setattr(settings, "sportradar_api_key", key)
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 1000)
    monkeypatch.setattr(settings, "auth_dev_bypass", False)


@pytest.fixture(autouse=True)
def registries():
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved_jobs = job_registry.snapshot_state()
    saved_metrics = analytics_registry.snapshot_state()
    analytics_registry._metrics.clear()
    analytics_registry._loaded = True
    nba_sportradar.register()
    scheduling.register()
    yield
    job_registry.restore_state(saved_jobs)
    analytics_registry.restore_state(saved_metrics)


def run_until_idle(factory, now=T0, limit=10):
    resolver = budget.make_budget_resolver(factory, lambda: now)
    ran = 0
    for _ in range(limit):
        n = asyncio.run(runner.run_provider_jobs_once(
            factory, now_fn=lambda: now, max_jobs=1, budget_resolver=resolver))
        if not n:
            break
        ran += n
    return ran


def job_status(factory, job_type):
    with factory() as db:
        return [(j.status, j.last_error) for j in db.scalars(
            select(ProviderJob).where(ProviderJob.job_type == job_type).order_by(ProviderJob.id))]


def enqueue_season(factory, now=T0):
    with factory() as db:
        runner.enqueue_job(db, "sportradar", "sportradar_season", SEASON, now=now,
                           max_attempts=sr_jobs.SPORTRADAR_MAX_ATTEMPTS)
        db.commit()


def import_everything(factory):
    assert scheduling.enqueue_sportradar_check(factory, now=T0)
    run_until_idle(factory)
    assert job_status(factory, "sportradar_check")[0][0] == "succeeded"
    assert job_status(factory, "sportradar_reference")[0][0] == "succeeded"
    enqueue_season(factory)
    run_until_idle(factory)
    assert job_status(factory, "sportradar_season")[0][0] == "succeeded"


def team_keys(factory, metric="team_net_rating"):
    with factory() as db:
        return sorted(db.scalars(select(AnalyticsValue.entity_key).where(
            AnalyticsValue.source_key == "sportradar", AnalyticsValue.metric_key == metric)))


def analyst_read(factory, metric, entity_type, key, roles=("analyst",)):
    with factory() as db:
        return read_metric(db, metric_key=metric, sport="nba", entity_type=entity_type, entity_key=key,
                           period_key="2026", roles=frozenset(roles), now=T0 + timedelta(hours=1))


@pytest.fixture
def client(monkeypatch):
    import main
    holder = {}

    def _get_db():
        s = holder["factory"]()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[get_db] = _get_db
    yield TestClient(main.app), holder
    main.app.dependency_overrides.pop(get_db, None)


def headers(factory):
    with factory() as db:
        users = {n: add_user(db, n, r) for n, r in (("plain", []), ("ana", ["analyst"]), ("boss", ["admin"]))}
        return {n: bearer(db, u) for n, u in users.items()}


def sr_row(body):
    return next(p for p in body["providers"] if p["provider"] == "sportradar")


def test_reference_and_season_import_visible_to_analyst(monkeypatch, tmp_path):
    set_flags(monkeypatch, True, KEY)
    fx = install_sportradar_fixtures(monkeypatch, key=KEY)
    factory = make_factory(tmp_path)
    import_everything(factory)
    assert fx.calls
    assert len(team_keys(factory)) == 30
    with factory() as db:
        players = db.scalars(select(AnalyticsValue.entity_key).where(
            AnalyticsValue.source_key == "sportradar", AnalyticsValue.entity_type == "player").distinct()).all()
        assert players  # linked fixture players only
        preview = build_preview(db, entity_type="team", metric_key="team_net_rating", limit=200,
                                now=T0 + timedelta(hours=1))
    assert preview["total"] == 30 and preview["rows"][0]["value"] >= preview["rows"][-1]["value"]
    env = analyst_read(factory, "team_net_rating", "team", team_keys(factory)[0])
    assert env["source"] == "sportradar" and env["status"] == "ok" and env["value"] is not None
    # derived binding wins for a regular user where both exist; restricted placeholder otherwise
    plain = analyst_read(factory, "team_net_rating", "team", team_keys(factory)[0], roles=())
    assert plain["value"] is None and plain["status"] == "restricted"


def test_preview_route_roles(monkeypatch, tmp_path, client):
    set_flags(monkeypatch, True, KEY)
    install_sportradar_fixtures(monkeypatch, key=KEY)
    factory = make_factory(tmp_path)
    import_everything(factory)
    c, holder = client
    holder["factory"] = factory
    h = headers(factory)
    assert c.get("/sportradar/preview").status_code == 401
    assert c.get("/sportradar/preview", headers=h["plain"]).status_code == 403
    analyst = c.get("/sportradar/preview", headers=h["ana"])
    assert analyst.status_code == 200 and "admin_notes" not in analyst.json() and analyst.json()["total"] > 0
    admin = c.get("/sportradar/preview", headers=h["boss"])
    assert admin.status_code == 200 and "admin_notes" in admin.json()
    assert KEY not in analyst.text and KEY not in admin.text


def test_flag_off_is_inert(monkeypatch, tmp_path, client):
    set_flags(monkeypatch, False, KEY)
    fx = install_sportradar_fixtures(monkeypatch, key=KEY)
    monkeypatch.setattr(settings, "sportradar_enabled", False)
    factory = make_factory(tmp_path)
    assert scheduling.enqueue_sportradar_check(factory, now=T0) is False
    assert run_until_idle(factory) == 0
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ProviderJob)) == 0
    assert fx.calls == []
    c, holder = client
    holder["factory"] = factory
    h = headers(factory)
    row = sr_row(c.get("/admin/providers", headers=h["boss"]).json())
    assert row["enabled"] is False


@pytest.mark.parametrize("key", [None, ""])
def test_flag_on_without_key_is_inert(monkeypatch, tmp_path, client, key):
    set_flags(monkeypatch, True, key)
    fx = install_sportradar_fixtures(monkeypatch, key=key)
    monkeypatch.setattr(settings, "sportradar_api_key", key)
    factory = make_factory(tmp_path)
    assert scheduling.enqueue_sportradar_check(factory, now=T0) is False
    assert run_until_idle(factory) == 0
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(ProviderJob)) == 0
    assert fx.calls == []
    c, holder = client
    holder["factory"] = factory
    row = sr_row(c.get("/admin/providers", headers=headers(factory)["boss"]).json())
    assert row["enabled"] is True and row["configured"] is False


def test_expired_key_is_contained_and_never_leaks(monkeypatch, tmp_path, client, caplog):
    caplog.set_level(logging.DEBUG)
    set_flags(monkeypatch, True, KEY)
    fx = install_sportradar_fixtures(monkeypatch, key=KEY)
    factory = make_factory(tmp_path)
    import_everything(factory)
    stored = len(team_keys(factory))
    with factory() as db:
        from src.models import ProviderHealth as PH
        db.add(PH(provider="espn", job_type="scoreboard", consecutive_failures=0))
        db.commit()
        others_before = sorted((r.provider, r.job_type, r.consecutive_failures, r.last_error)
                               for r in db.scalars(select(PH).where(PH.provider != "sportradar")))
    fx.responses["/"] = (403, {"message": "Forbidden"})
    assert scheduling.enqueue_sportradar_check(factory, now=LATER)
    run_until_idle(factory, now=LATER)
    checks = job_status(factory, "sportradar_check")
    assert checks[-1][0] == "failed" and AUTH_REJECTED_PREFIX in checks[-1][1]
    assert len(team_keys(factory)) == stored  # stored values stay
    # sportradar freshness binding reports a failing freshness job instead of ok
    key = team_keys(factory)[0]
    with factory() as db:
        env = read_metric(db, metric_key="team_net_rating", sport="nba", entity_type="team", entity_key=key,
                          period_key="2026", roles=frozenset({"analyst"}), now=LATER)
    assert env["source"] == "sportradar" and env["status"] == "failed" and env["value"] is not None
    c, holder = client
    holder["factory"] = factory
    admin = c.get("/admin/providers", headers=headers(factory)["boss"])
    assert admin.status_code == 200
    assert sr_row(admin.json())["auth_rejected"] is True
    with factory() as db:
        others_after = sorted((r.provider, r.job_type, r.consecutive_failures, r.last_error)
                              for r in db.scalars(select(ProviderHealth).where(ProviderHealth.provider != "sportradar")))
        assert others_after == others_before
        health_dump = json.dumps([
            [str(getattr(r, col.name)) for col in ProviderHealth.__table__.columns]
            for r in db.scalars(select(ProviderHealth))])
        job_dump = " ".join(str(j.last_error) + str(j.cursor_json) for j in db.scalars(select(ProviderJob)))
    for text in (caplog.text, admin.text, health_dump, job_dump):
        assert KEY not in text


def test_purge_removes_stored_values(monkeypatch, tmp_path, client):
    set_flags(monkeypatch, True, KEY)
    install_sportradar_fixtures(monkeypatch, key=KEY)
    factory = make_factory(tmp_path)
    import_everything(factory)
    key = team_keys(factory)[0]
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AnalyticsValue)) > 0
        purge_sportradar_data(db)
        db.commit()
    with factory() as db:
        preview = build_preview(db, entity_type="team", now=T0)
        assert preview["total"] == 0 and preview["rows"] == []
    assert analyst_read(factory, "team_net_rating", "team", key)["value"] is None
    c, holder = client
    holder["factory"] = factory
    row = sr_row(c.get("/admin/providers", headers=headers(factory)["boss"]).json())
    assert row["trial"]["stored_count"] == 0
