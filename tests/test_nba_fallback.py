"""SC2: with stats.nba.com disabled AND blocked, derived efficiency and ratings still render (14-14).

Real runner, real derive job, real API router, throwaway Postgres database, no network: a socket
guard fails the test if anything tries to connect.
"""
import asyncio
import socket
from datetime import datetime

import pytest
from sqlalchemy import select

from src.config.settings import settings
from src.jobs import registry as job_registry
from src.jobs import runner
from src.models import AnalyticsValue, Player, PlayerGameStat, ProviderJob
from src.nba_analytics import derive, scheduling
from src.providers import registry as provider_registry
from src.providers.stats_nba import http
from tests._nba_api_helpers import BASE, all_sources, make_env
from tests._pgdb import pg_engine, session_factory
from tests.test_nba_rollup import seed_game

T0 = datetime(2026, 11, 17, 12, 0, 0)
SEASON = 2026
CELTICS, OTHER = "2", "1"
PLAYER_ESPN = "9001"


@pytest.fixture(autouse=True)
def blocked_and_disabled(monkeypatch):
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved = job_registry.snapshot_state()
    scheduling.register()
    monkeypatch.setattr(settings, "nba_stats_enabled", False)  # the shipped default
    # stats.nba.com is blocked: the circuit breaker is open
    http.reset_state()
    for _ in range(settings.nba_stats_breaker_failures):
        http.nba_stats_breaker.record_failure()
    assert http.nba_stats_breaker.is_open()

    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def guarded(real):
        def connect(self, address, *args, **kwargs):
            # asyncio on Windows opens a loopback socketpair; anything else is a network call
            if not (isinstance(address, tuple) and address and address[0] in ("127.0.0.1", "::1", "localhost")):
                raise AssertionError(f"network call attempted: {address!r}")
            return real(self, address, *args, **kwargs)
        return connect

    monkeypatch.setattr(socket.socket, "connect", guarded(real_connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guarded(real_connect_ex))
    yield
    http.reset_state()
    job_registry.restore_state(saved)


@pytest.fixture
def factory():
    return session_factory(pg_engine())


def seed_box_scores(factory):
    with factory() as db:
        for i in range(3):
            seed_game(db, f"fb-{i}", home=CELTICS, away=OTHER)
        # an API path needs a numeric ESPN id: give one Celtics player one
        player = db.execute(
            select(Player).join(PlayerGameStat, PlayerGameStat.player_id == Player.id)
            .where(PlayerGameStat.team_id == CELTICS).order_by(Player.id)).scalars().first()
        player.espn_id = PLAYER_ESPN
        db.commit()


def run_derive(factory):
    specs = scheduling.backfill_plan(SEASON, SEASON, now=T0, stats_enabled=False)
    assert [s[1:3] for s in specs] == [("nba_derive", f"season:{SEASON}")]
    assert scheduling.enqueue_specs(factory, specs, T0) == {"queued": 1, "already_queued": 0}
    return asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: T0, max_jobs=3))


def rows_of(body):
    return {r["key"]: r for g in body["groups"] for r in g["rows"]}


def test_derived_values_and_pages_survive_a_disabled_and_blocked_feed(factory, monkeypatch):
    seed_box_scores(factory)
    assert run_derive(factory) == 1
    with factory() as db:
        job = db.execute(select(ProviderJob).where(ProviderJob.job_type == "nba_derive")).scalar_one()
        assert job.status == "succeeded" and job.provider is None
        stored = db.execute(select(AnalyticsValue.source_key, AnalyticsValue.calc_version)).all()
        assert stored and {s for s, _ in stored} == {"derived"} and {c for _, c in stored} == {derive.CALC_VERSION}

    with factory() as db:
        client, _ = make_env(monkeypatch, db)
        player = client.get(f"{BASE}/players/{PLAYER_ESPN}/advanced", params={"season": SEASON})
        team = client.get(f"{BASE}/teams/{CELTICS}", params={"season": SEASON})
    for response in (player, team):
        assert response.status_code == 200, response.text
        body = response.json()
        # every row is derived, at the current formula version; the feed never contributed
        assert all_sources(body) == {"derived"}, all_sources(body)
        assert body["attribution"]["nba_stats"] is False
        assert body["attribution"]["derived_calc_version"] == derive.CALC_VERSION
        assert body["has_usable_group"] is True
        rows = rows_of(body)
        assert rows and {r["source"] for r in rows.values()} == {"derived"}
        assert {r["calc_version"] for r in rows.values()} == {derive.CALC_VERSION}
        # the stats.nba.com-only pieces are hidden, not zero-filled
        assert body["shots"] is None and body["lineups"] == []
        assert "onoff" not in {g["key"] for g in body["groups"]}
        assert "stats.nba.com" not in response.text.replace("stats.nba.com-only", "")
    assert {"ts_pct"} <= set(rows_of(player.json()))
    assert {"team_off_rating", "team_def_rating", "team_net_rating"} <= set(rows_of(team.json()))


def test_the_derive_job_does_not_need_the_feed_to_be_enabled_or_healthy(factory):
    """The claim path runs a provider-less job while nba_stats jobs are skipped (provider disabled)."""
    seed_box_scores(factory)
    with factory() as db:
        runner.enqueue_job(db, "nba_stats", "nba_stats_check", "check:all", now=T0, max_attempts=1)
        db.commit()
    assert run_derive(factory) == 1
    with factory() as db:
        by_type = {j.job_type: j.status for j in db.execute(select(ProviderJob)).scalars()}
    assert by_type == {"nba_derive": "succeeded", "nba_stats_check": "queued"}
