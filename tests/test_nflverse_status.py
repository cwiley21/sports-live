from datetime import datetime, timedelta

from tests._pgdb import pg_engine

import pytest
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import status as S
from src.config.settings import settings
from src.models import NflverseAsset, ProviderHealth, ProviderJob

NOW = datetime(2026, 11, 10, 12, 0, 0)


@pytest.fixture
def db():
    engine = pg_engine()

    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def asset(db, dataset, part, **kw):
    kw.setdefault("sha256", "a")
    kw.setdefault("activated_at", NOW - timedelta(days=30))
    kw.setdefault("state", "active")
    db.add(NflverseAsset(dataset=dataset, partition=part, **kw))
    db.commit()


def check(db, age=timedelta(hours=1)):
    db.add(ProviderHealth(provider="nflverse", job_type="nflverse_check",
                          last_success_at=NOW - age))
    db.commit()


def job(db, key, status):
    db.add(ProviderJob(provider="nflverse", job_type="nflverse_fetch", partition_key=key,
                       status=status, run_after=NOW))
    db.commit()


def test_missing(db):
    check(db)
    assert S.dataset_status(db, "pbp", "2025", NOW) == "missing"


def test_failed_partition_isolated(db):
    check(db)
    asset(db, "pbp", "2018")
    asset(db, "pbp", "2026")
    asset(db, "pbp", "2017", activated_at=None, state="staged")  # never went live
    job(db, "pbp:2018", "failed")
    job(db, "pbp:2017", "failed")
    assert S.dataset_status(db, "pbp", "2017", NOW) == "failed"
    assert S.dataset_status(db, "pbp", "pbp:2026", NOW) == "usable"


def test_failed_refresh_keeps_live_generation_usable(db):
    """HI-03: a failed re-import must not hide the previous, still-live generation."""
    check(db)
    asset(db, "pbp", "2018")
    job(db, "pbp:2018", "failed")
    assert S.dataset_status(db, "pbp", "2018", NOW) == "usable"
    asset(db, "pbp", "2019", upstream_sha256="b", upstream_seen_at=NOW - timedelta(hours=49))
    job(db, "pbp:2019", "failed")
    assert S.dataset_status(db, "pbp", "2019", NOW) == "stale"  # the freshness rule still applies
    assert S.dataset_status(db, "pbp", "2016", NOW) == "missing"
    job(db, "pbp:2016", "failed")
    assert S.dataset_status(db, "pbp", "2016", NOW) == "failed"


def test_later_success_clears_failure(db):
    check(db)
    asset(db, "pbp", "2018")
    job(db, "pbp:2018", "failed")
    job(db, "pbp:2018", "succeeded")
    assert S.dataset_status(db, "pbp", "2018", NOW) == "usable"


def test_check_age(db):
    asset(db, "pbp", "2024")  # completed season, old activation
    assert S.dataset_status(db, "pbp", "2024", NOW) == "stale"  # no check ever
    check(db, age=timedelta(days=5))
    assert S.dataset_status(db, "pbp", "2024", NOW) == "stale"
    health = db.get(ProviderHealth, ("nflverse", "nflverse_check"))
    health.last_success_at = NOW - timedelta(hours=2)
    db.commit()
    assert S.dataset_status(db, "pbp", "2024", NOW) == "usable"


def test_unapplied_digest(db):
    check(db)
    asset(db, "pbp", "2025", upstream_sha256="b", upstream_seen_at=NOW - timedelta(hours=47))
    asset(db, "pbp", "2026", upstream_sha256="b", upstream_seen_at=NOW - timedelta(hours=49))
    assert S.dataset_status(db, "pbp", "2025", NOW) == "usable"
    assert S.dataset_status(db, "pbp", "2026", NOW) == "stale"


def test_season_gates_never_zero(db):
    check(db)
    asset(db, "ngs", "all")
    asset(db, "ftn", "2021")
    asset(db, "pbp", "2021")
    m = S.metric_season_status
    assert m(db, "ngs_ryoe_per_att", 2017, "REG", NOW, has_value=True) == "missing"
    assert m(db, "team_def_blitz_rate", 2021, "REG", NOW, has_value=True) == "missing"
    assert m(db, "ngs_time_to_throw", 2021, "REG", NOW, has_value=True) == "usable"


def test_season_type_gates_and_has_value(db):
    check(db)
    asset(db, "ngs", "all")
    asset(db, "stats", "2025")
    asset(db, "pbp", "2025")
    m = S.metric_season_status
    assert m(db, "ngs_separation", 2025, "POST", NOW, has_value=True) == "missing"
    assert m(db, "target_share", 2025, "BOTH", NOW, has_value=True) == "missing"
    assert m(db, "target_share", 2025, "REG", NOW, has_value=True) == "usable"
    assert m(db, "epa_per_dropback", 2025, "BOTH", NOW, has_value=False) == "missing"
    assert m(db, "epa_per_dropback", 2026, "REG", NOW, has_value=True) == "missing"


def test_blitz_needs_both_datasets(db):
    check(db)
    asset(db, "ftn", "2025")
    m = S.metric_season_status
    assert m(db, "team_def_blitz_rate", 2025, "REG", NOW, has_value=True) == "missing"
    asset(db, "pbp", "2025")
    assert m(db, "team_def_blitz_rate", 2025, "REG", NOW, has_value=True) == "usable"


def test_thresholds_from_settings(db, monkeypatch):
    asset(db, "pbp", "2025")
    check(db, age=timedelta(days=2))
    assert S.dataset_status(db, "pbp", "2025", NOW) == "usable"
    monkeypatch.setattr(settings, "nflverse_stale_after_days", 1)
    assert S.dataset_status(db, "pbp", "2025", NOW) == "stale"
