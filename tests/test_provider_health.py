"""Persisted provider health: redaction, truncation, windows."""

from tests._pgdb import pg_engine
from datetime import datetime, timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from src.config import settings
from src.jobs import health
from src.models import ProviderHealthEvent

NOW = datetime(2026, 11, 10, 12, 0, 0)


@pytest.fixture
def db():
    engine = pg_engine()

    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def test_health_redacts_and_truncates(db, monkeypatch):
    monkeypatch.setattr(settings, "odds_api_key", "SECRETKEY123")
    monkeypatch.setattr(settings, "provider_error_max_chars", 60)
    err = "GET https://x/odds?apiKey=SECRETKEY123&a=1 failed SECRETKEY123 " + "z" * 200
    health.record_failure(db, "odds_api", "odds_refresh", err, NOW)
    db.commit()
    ev = db.query(ProviderHealthEvent).one()
    assert "SECRETKEY123" not in ev.error and len(ev.error) <= 60
    summary = health.provider_summary(db, "odds_api", NOW)
    assert "SECRETKEY123" not in (summary["last_error"] or "")
    assert health.consecutive_failures(db, "odds_api", "odds_refresh") == 1


def test_success_resets_consecutive(db):
    health.record_failure(db, "p", "j", "e1", NOW)
    health.record_failure(db, "p", "j", "e2", NOW)
    assert health.consecutive_failures(db, "p", "j") == 2
    health.record_success(db, "p", "j", NOW + timedelta(minutes=1))
    assert health.consecutive_failures(db, "p", "j") == 0
    assert health.last_success(db, "p", "j") == NOW + timedelta(minutes=1)
    assert health.last_success(db, "p", "other") is None


def test_failures_24h_window(db):
    health.record_failure(db, "p", "j", "old", NOW - timedelta(hours=30))
    health.record_failure(db, "p", "j", "recent1", NOW - timedelta(hours=2))
    health.record_failure(db, "p", "j", "recent2", NOW - timedelta(hours=1))
    s = health.provider_summary(db, "p", NOW)
    assert s["failures_24h"] == 2 and s["last_error"] == "recent2" and s["last_success_at"] is None


def test_events_pruned_after_seven_days(db):
    health.record_failure(db, "p", "j", "ancient", NOW - timedelta(days=9))
    health.record_failure(db, "p", "j", "now", NOW)
    db.commit()
    assert [e.error for e in db.query(ProviderHealthEvent).all()] == ["now"]
