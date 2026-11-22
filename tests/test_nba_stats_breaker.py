"""stats.nba.com block and throttle through the real runner, adapter and HTTP layer (14-14, SC2).

Only the transport is faked (httpx.MockTransport): the job runner, the nba_stats handler, the adapter,
the paced HTTP client with its retries and the circuit breaker are all real. No network, and the
retry sleeps are replaced by a fake clock so the test is instant.
"""
import asyncio
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from src.config.settings import settings
from src.jobs import registry as job_registry
from src.jobs import runner
from src.models import ProviderHealth, ProviderJob
from src.nba_analytics import scheduling, stats_jobs
from src.providers import registry as provider_registry
from src.providers.stats_nba import http
from tests._nba_stats_helpers import reset_http_state
from tests._pgdb import pg_engine, session_factory

T0 = datetime(2026, 11, 17, 12, 0, 0)
PARTITION = "season:2026:REG:leaguedashplayerstats"  # one HTTP call per unit
REAL_CLIENT = httpx.AsyncClient


@pytest.fixture(autouse=True)
def state(monkeypatch):
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved = job_registry.snapshot_state()
    stats_jobs.register_stats_handlers()
    monkeypatch.setattr(settings, "nba_stats_enabled", True)  # the runner skips a disabled provider
    reset_http_state(monkeypatch)
    yield
    http.reset_state()
    job_registry.restore_state(saved)


@pytest.fixture
def factory():
    return session_factory(pg_engine())


class Wire:
    """Replaces the transport behind every httpx.AsyncClient the adapter opens; counts requests."""

    def __init__(self, monkeypatch, handler):
        self.requests = []
        self.handler = handler

        def serve(request):
            self.requests.append(request)
            return self.handler(request)

        def make(*args, **kwargs):
            kwargs.pop("transport", None)
            return REAL_CLIENT(*args, transport=httpx.MockTransport(serve), **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", make)


def timeouts(request):
    raise httpx.ReadTimeout("simulated block", request=request)


def enqueue(factory):
    with factory() as db:
        scheduling.enqueue_or_rearm(db, "nba_stats", stats_jobs.JOB_SEASON, PARTITION, T0, max_attempts=1)
        db.commit()


def run(factory):
    return asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: T0, max_jobs=1))


def the_job(factory):
    with factory() as db:
        return db.execute(select(ProviderJob).where(ProviderJob.job_type == stats_jobs.JOB_SEASON)).scalar_one()


def health(factory):
    with factory() as db:
        return db.execute(select(ProviderHealth).where(ProviderHealth.provider == "nba_stats")).scalars().all()


def test_three_timeouts_open_the_breaker_fail_the_job_and_stop_further_calls(factory, monkeypatch):
    wire = Wire(monkeypatch, timeouts)
    enqueue(factory)
    assert run(factory) == 1
    # the HTTP layer tried three times (original plus two paced retries), then the breaker opened
    assert len(wire.requests) == settings.nba_stats_breaker_failures == 3
    assert http.nba_stats_breaker.is_open()
    job = the_job(factory)
    assert job.status == "failed"  # failed, not deferred: a block is visible
    assert "timeout" in (job.last_error or "").lower()
    rows = health(factory)
    assert rows and rows[0].consecutive_failures == 1 and rows[0].last_error

    # the next attempt (a fresh run of the same partition) makes no request at all
    enqueue(factory)  # re-arms the exhausted failed row
    assert run(factory) == 1
    assert len(wire.requests) == 3
    job = the_job(factory)
    assert job.status == "failed" and "circuit open" in (job.last_error or "")
    assert health(factory)[0].consecutive_failures == 2


def test_a_429_defers_the_job_with_a_30_second_retry_and_records_no_failure(factory, monkeypatch):
    wire = Wire(monkeypatch, lambda request: httpx.Response(429))
    enqueue(factory)
    assert run(factory) == 1
    assert len(wire.requests) == 1  # a throttle is not retried inside the HTTP layer
    job = the_job(factory)
    assert job.status == "queued" and (job.attempts or 0) == 0  # the attempt was not consumed
    assert job.run_after == T0 + timedelta(seconds=stats_jobs.THROTTLE_RETRY_SECONDS) == T0 + timedelta(seconds=30)
    assert not http.nba_stats_breaker.is_open()
    assert all(r.consecutive_failures == 0 for r in health(factory))


def test_a_403_fails_the_job_without_retrying(factory, monkeypatch):
    wire = Wire(monkeypatch, lambda request: httpx.Response(403))
    enqueue(factory)
    assert run(factory) == 1
    assert len(wire.requests) == 1
    job = the_job(factory)
    assert job.status == "failed" and "403" in (job.last_error or "")
    assert health(factory)[0].consecutive_failures == 1


def test_a_queued_job_is_not_picked_up_while_the_feed_is_disabled(factory, monkeypatch):
    wire = Wire(monkeypatch, timeouts)
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    enqueue(factory)
    assert run(factory) == 0
    assert wire.requests == [] and the_job(factory).status == "queued"
