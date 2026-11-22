"""Sportradar reference job, resume, budget deferral and auth failure (13-11). Fully offline."""
import asyncio
import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from src.analytics import registry as analytics_registry
from src.analytics.metrics import nba_sportradar
from src.config.settings import settings
from src.ingest.parse_util import fold_name
from src.jobs import budget
from src.jobs import registry as job_registry
from src.jobs import runner
from src.models import AnalyticsValue, Player, ProviderHealth, ProviderIdLink, ProviderJob
from src.providers import registry as provider_registry
from src.providers.sportradar import teams
from src.providers.sportradar.http import AUTH_REJECTED_PREFIX
from src.sportradar import jobs as sr_jobs
from tests._pgdb import file_engine, session_factory, truncate_all
from tests.sportradar_fixture_provider import (
    REFERENCES, fixture_player, install_sportradar_fixtures, team_uuid)

T0 = datetime(2026, 11, 12, 12, 0, 0)
KEY = "FAKE-SECRET-0123456789abcdef"
SEEDED = ((0, 0), (0, 1), (1, 0), (1, 1))  # (team index, player index) present in the app
SEASON = "season:2026:REG"
_POS = ("G", "G", "F", "C")


@pytest.fixture(autouse=True)
def state(monkeypatch):
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved_handlers = job_registry.snapshot_state()
    saved_metrics = analytics_registry.snapshot_state()
    analytics_registry._metrics.clear()
    analytics_registry._loaded = True
    nba_sportradar.register()
    for cls in sr_jobs.HANDLERS:
        if job_registry.get_handler("sportradar", cls.job_type) is None:
            job_registry.register_handler(cls())
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 1000)
    yield
    job_registry.restore_state(saved_handlers)
    analytics_registry.restore_state(saved_metrics)


@pytest.fixture
def fx(monkeypatch):
    return install_sportradar_fixtures(monkeypatch, key=KEY)


def make_factory(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    engine = file_engine(tmp_path)
    # The clean comparison and interrupted run now reuse the session database.
    truncate_all(engine)
    factory = session_factory(engine)
    with factory() as db:
        for t, ref in enumerate(REFERENCES):  # one unrelated player per team makes the team known
            team = teams.NBA_TEAMS[ref]
            db.add(Player(espn_id=f"F{t}", sport="nba", name=f"Roster Filler {t}",
                          search_name=fold_name(f"Roster Filler {t}"), position_abbr="G",
                          birth_date=date(1980, 1, 1), current_team_id=team.espn_id,
                          current_team_abbr=team.sr_alias))
        for t, i in SEEDED:
            ref = REFERENCES[t]
            p = fixture_player(ref, i)
            team = teams.NBA_TEAMS[ref]
            db.add(Player(espn_id=f"A{t}{i}", sport="nba", name=p["full_name"],
                          search_name=fold_name(p["full_name"]), position_abbr=_POS[i],
                          birth_date=date.fromisoformat(p["birth_date"]),
                          current_team_id=team.espn_id, current_team_abbr=team.sr_alias))
        db.commit()
    return factory


def enqueue(factory, job_type, partition, now=T0):
    with factory() as db:
        job, _ = runner.enqueue_job(db, "sportradar", job_type, partition, now=now,
                                    max_attempts=sr_jobs.SPORTRADAR_MAX_ATTEMPTS)
        db.commit()
        return job.id


def run(factory, now=T0, max_jobs=5):
    resolver = budget.make_budget_resolver(factory, lambda: now)
    return asyncio.run(runner.run_provider_jobs_once(
        factory, now_fn=lambda: now, max_jobs=max_jobs, budget_resolver=resolver))


def job(factory, jid):
    with factory() as db:
        return db.get(ProviderJob, jid)


def run_reference(factory):
    jid = enqueue(factory, "sportradar_reference", "reference:all")
    run(factory)
    return jid


def value_rows(factory):
    with factory() as db:
        rows = db.scalars(select(AnalyticsValue)).all()
        return sorted((r.metric_key, r.entity_type, r.entity_key, r.period_key, r.version, r.value_num,
                       r.sample_size, r.source_ref) for r in rows)


def link_count(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(ProviderIdLink))


def test_reference_run_links_teams_and_players(fx, tmp_path):
    factory = make_factory(tmp_path)
    jid = run_reference(factory)
    j = job(factory, jid)
    assert j.status == "succeeded" and j.max_attempts == 1, j.last_error
    cursor = json.loads(j.cursor_json)
    assert cursor["team_index"] == 30 and len(cursor["teams"]) == 30
    ident = cursor["identity"]
    assert ident["team"]["linked"] == 30
    assert ident["player"]["linked"] == len(SEEDED)
    p = ident["player"]
    assert p["not_in_app"] + p["quarantined"] + p["linked"] == 30 * 4  # colliding birth dates quarantine
    assert len(fx.calls) == 31


def test_second_reference_run_is_unchanged(fx, tmp_path):
    factory = make_factory(tmp_path)
    run_reference(factory)
    before = link_count(factory)
    jid = run_reference(factory)
    ident = json.loads(job(factory, jid).cursor_json)["identity"]
    assert ident["team"]["unchanged"] == 30 and ident["team"]["linked"] == 0
    assert ident["player"]["unchanged"] >= len(SEEDED) and ident["player"]["linked"] == 0
    assert link_count(factory) == before


def test_wrong_partition_for_handler_fails_without_request(fx, tmp_path):
    factory = make_factory(tmp_path)
    jid = enqueue(factory, "sportradar_reference", SEASON)
    run(factory)
    assert job(factory, jid).status == "failed" and not fx.calls


def test_crash_then_retry_resumes_and_equals_clean_run(fx, tmp_path):
    clean = make_factory(tmp_path / "clean")
    run_reference(clean)
    enqueue(clean, "sportradar_season", SEASON)
    run(clean)
    want = value_rows(clean)
    assert want

    factory = make_factory(tmp_path)
    run_reference(factory)
    fx.responses[f"teams/{team_uuid(REFERENCES[12])}/statistics"] = (503, "down")
    jid = enqueue(factory, "sportradar_season", SEASON)
    run(factory)
    j = job(factory, jid)
    assert (j.status, j.attempts, j.max_attempts) == ("failed", 1, 1)
    assert json.loads(j.cursor_json)["team_index"] == 12
    assert run(factory, now=T0 + timedelta(hours=1)) == 0  # not re-claimed automatically
    partial = value_rows(factory)
    assert 0 < len(partial) < len(want)

    fx.responses.clear()
    with factory() as db:
        runner.retry_job(db, jid, now=T0 + timedelta(hours=2))
    run(factory, now=T0 + timedelta(hours=2))
    assert job(factory, jid).status == "succeeded"
    assert value_rows(factory) == want


def test_budget_refusal_defers_without_consuming_attempt(fx, tmp_path, monkeypatch):
    clean = make_factory(tmp_path / "clean")
    run_reference(clean)
    enqueue(clean, "sportradar_season", SEASON)
    run(clean)
    want = value_rows(clean)

    factory = make_factory(tmp_path)
    run_reference(factory)
    later = T0 + timedelta(days=2)  # a fresh UTC day: reference spend is out of the window
    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 5)
    jid = enqueue(factory, "sportradar_season", SEASON, now=later)
    calls_before = len(fx.calls)
    run(factory, now=later)
    j = job(factory, jid)
    assert j.status == "queued" and j.attempts == 0
    assert len(fx.calls) - calls_before == 5
    assert json.loads(j.cursor_json)["team_index"] == 4

    monkeypatch.setattr(settings, "sportradar_daily_call_cap", 1000)
    run(factory, now=later + timedelta(days=1))
    assert job(factory, jid).status == "succeeded"
    assert value_rows(factory) == want


def test_throttle_defers_without_consuming_attempt_then_resumes(fx, tmp_path):
    # Live job 90 (2026-11-13) died on one HTTP 429 because max_attempts is 1. A throttle means
    # "slow down": the job must stay queued with its cursor and finish once the throttle clears.
    clean = make_factory(tmp_path / "clean")
    run_reference(clean)
    enqueue(clean, "sportradar_season", SEASON)
    run(clean)
    want = value_rows(clean)

    factory = make_factory(tmp_path)
    run_reference(factory)
    fx.responses[f"teams/{team_uuid(REFERENCES[3])}/statistics"] = (429, "slow down")
    jid = enqueue(factory, "sportradar_season", SEASON)
    run(factory)
    j = job(factory, jid)
    assert (j.status, j.attempts) == ("queued", 0)
    assert json.loads(j.cursor_json)["team_index"] == 3
    assert j.run_after >= T0 + timedelta(seconds=sr_jobs.THROTTLE_RETRY_SECONDS)

    fx.responses.clear()
    run(factory, now=T0 + timedelta(minutes=5))
    assert job(factory, jid).status == "succeeded"
    assert value_rows(factory) == want


def test_auth_failure_fails_once_cleanly(fx, tmp_path):
    fx.responses["league/hierarchy"] = (403, {"message": "forbidden"})
    factory = make_factory(tmp_path)
    jid = enqueue(factory, "sportradar_season", SEASON)
    run(factory)
    j = job(factory, jid)
    assert j.status == "failed" and j.attempts == 1
    assert AUTH_REJECTED_PREFIX in j.last_error and KEY not in j.last_error
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AnalyticsValue)) == 0
        health = db.get(ProviderHealth, ("sportradar", "sportradar_season"))
        assert health.consecutive_failures == 1 and KEY not in (health.last_error or "")
    assert run(factory, now=T0 + timedelta(hours=1)) == 0


def test_cursor_labels():
    h = sr_jobs.SportradarReferenceHandler()
    assert h.cursor_label({}) == "Not started"
    assert h.cursor_label({"teams": ["a", "b", "c"], "team_index": 2}) == "Roster 2 of 3"
    assert sr_jobs.SportradarSeasonHandler().cursor_label(
        {"teams": ["a", "b"], "team_index": 1}) == "Team 1 of 2"
