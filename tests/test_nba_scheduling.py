"""NBA scheduling: season helpers, gated enqueue, registration, backfill CLI and main.py wiring (14-14).

Database tests use the throwaway test database. Nothing here touches the network.
"""
import socket
from datetime import date, datetime

import pytest
from sqlalchemy import func, select

import main
from src.config.settings import settings
from src.jobs import registry as job_registry
from src.models import ProviderJob
from src.nba_analytics import derive_jobs, season, scheduling, stats_jobs
from src.providers import registry as provider_registry
from tests._pgdb import pg_engine, session_factory

NOV = datetime(2026, 11, 17, 12, 0, 0)  # in season; the current ESPN label is 2027
AUG = datetime(2026, 8, 17, 12, 0, 0)  # paused months
NBA_JOB_TYPES = {stats_jobs.JOB_CHECK, stats_jobs.JOB_SEASON, stats_jobs.JOB_TEAM_UNIT,
                 stats_jobs.JOB_IDENTITY, derive_jobs.JOB_DERIVE, derive_jobs.JOB_BIO}


@pytest.fixture(autouse=True)
def state(monkeypatch):
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved = job_registry.snapshot_state()
    monkeypatch.setattr(stats_jobs.NbaStatsCheckHandler, "postseason_fn",
                        stats_jobs.NbaStatsCheckHandler.postseason_fn)  # restored on teardown
    # the shipped defaults: everything NBA-automatic is off
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    monkeypatch.setattr(settings, "nba_derive_enabled", False)
    monkeypatch.setattr(settings, "nba_bio_backfill_enabled", False)
    yield
    job_registry.restore_state(saved)


@pytest.fixture
def factory():
    return session_factory(pg_engine())


def nba_rows(factory):
    with factory() as db:
        return [(j.provider, j.job_type, j.partition_key, j.status, j.max_attempts) for j in
                db.execute(select(ProviderJob).where(ProviderJob.job_type.in_(NBA_JOB_TYPES))
                           .order_by(ProviderJob.id)).scalars()]


def boom_factory():
    raise AssertionError("no database session may be opened")


# ------------------------------------------------------------------ settings defaults

def test_new_settings_default_off_in_code():
    from src.config.settings import Settings
    fields = Settings.model_fields
    assert fields["nba_stats_enabled"].default is False
    assert fields["nba_derive_enabled"].default is False
    assert fields["nba_bio_backfill_enabled"].default is False


# ------------------------------------------------------------------ season helpers

@pytest.mark.parametrize("day,expected", [
    (date(2026, 7, 1), False), (date(2026, 9, 30), False), (date(2026, 10, 1), True),
    (date(2026, 6, 30), True), (date(2026, 1, 15), True), (date(2026, 8, 15), False)])
def test_in_season(day, expected):
    assert season.in_season(day) is expected


@pytest.mark.parametrize("day,expected", [
    (date(2026, 4, 13), False), (date(2026, 4, 14), True), (date(2026, 6, 30), True),
    (date(2026, 7, 1), False), (date(2026, 11, 17), False), (date(2026, 3, 1), False)])
def test_postseason_active(day, expected):
    assert season.postseason_active(day) is expected


def test_current_label():
    assert season.current_label(date(2026, 11, 17)) == 2027
    assert season.current_label(date(2026, 3, 1)) == 2026
    assert season.current_label(datetime(2026, 11, 17, 12)) == 2027


def test_datetime_uses_the_eastern_day():
    # 02:00 UTC on Oct 1 is still Sep 30 in US Eastern: still paused
    assert season.in_season(datetime(2026, 10, 1, 2, 0)) is False
    assert season.in_season(datetime(2026, 10, 1, 12, 0)) is True


# ------------------------------------------------------------------ stats check enqueue

def test_stats_check_is_a_noop_without_opening_a_session_when_disabled():
    assert settings.nba_stats_enabled is False
    assert scheduling.enqueue_nba_stats_check(boom_factory, now=NOV) is None


def test_stats_check_is_a_noop_out_of_season(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    assert scheduling.enqueue_nba_stats_check(boom_factory, now=AUG) is None


def test_stats_check_enqueues_one_job_then_dedupes(factory, monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    assert scheduling.enqueue_nba_stats_check(factory, now=NOV) is True
    assert scheduling.enqueue_nba_stats_check(factory, now=NOV) is False
    assert nba_rows(factory) == [("nba_stats", "nba_stats_check", "check:all", "queued", 1)]


# ------------------------------------------------------------------ derive and bio enqueue

def test_derive_enqueue_is_a_noop_by_default_without_a_session():
    assert scheduling.enqueue_nba_derive(boom_factory, now=NOV) is None


def test_derive_enqueue_is_a_noop_out_of_season(monkeypatch):
    monkeypatch.setattr(settings, "nba_derive_enabled", True)
    monkeypatch.setattr(settings, "nba_bio_backfill_enabled", True)
    assert scheduling.enqueue_nba_derive(boom_factory, now=AUG) is None


def test_derive_enqueues_in_season_with_nba_stats_disabled(factory, monkeypatch):
    monkeypatch.setattr(settings, "nba_derive_enabled", True)
    assert settings.nba_stats_enabled is False
    assert scheduling.enqueue_nba_derive(factory, now=NOV) == ["nba_derive"]
    assert nba_rows(factory) == [(None, "nba_derive", "season:2027", "queued", 3)]
    assert scheduling.enqueue_nba_derive(factory, now=NOV) == []  # already queued


def test_bio_backfill_has_its_own_switch(factory, monkeypatch):
    monkeypatch.setattr(settings, "nba_bio_backfill_enabled", True)
    assert scheduling.enqueue_nba_derive(factory, now=NOV) == ["nba_bio_backfill"]
    assert nba_rows(factory) == [(None, "nba_bio_backfill", "bio:nba", "queued", 3)]


def test_both_switches_queue_both_jobs(factory, monkeypatch):
    monkeypatch.setattr(settings, "nba_derive_enabled", True)
    monkeypatch.setattr(settings, "nba_bio_backfill_enabled", True)
    assert scheduling.enqueue_nba_derive(factory, now=NOV) == ["nba_derive", "nba_bio_backfill"]


def test_enqueue_or_rearm_requeues_an_exhausted_failed_row_for_both_provider_values(factory):
    for provider, job_type, partition in (("nba_stats", "nba_stats_season", "season:2026:REG:leaguedashteamstats"),
                                          (None, "nba_derive", "season:2026")):
        with factory() as db:
            assert scheduling.enqueue_or_rearm(db, provider, job_type, partition, NOV, max_attempts=1)
            db.commit()
        with factory() as db:
            row = db.execute(select(ProviderJob).where(ProviderJob.job_type == job_type)).scalar_one()
            row.status, row.attempts, row.last_error = "failed", 1, "boom"
            db.commit()
        with factory() as db:
            assert scheduling.enqueue_or_rearm(db, provider, job_type, partition, NOV, max_attempts=1) is True
            db.commit()
        with factory() as db:
            rows = db.execute(select(ProviderJob).where(ProviderJob.job_type == job_type)).scalars().all()
            assert len(rows) == 1 and rows[0].status == "queued" and rows[0].attempts == 0
            assert rows[0].last_error is None
            # a queued row is active: a further request is a no-op
            assert scheduling.enqueue_or_rearm(db, provider, job_type, partition, NOV, max_attempts=1) is False


# ------------------------------------------------------------------ registration

def test_register_installs_handlers_and_the_postseason_test_and_is_idempotent():
    scheduling.register()
    scheduling.register()
    for provider, job_type in (("nba_stats", "nba_stats_season"), ("nba_stats", "nba_stats_team_unit"),
                               ("nba_stats", "nba_stats_identity"), ("nba_stats", "nba_stats_check"),
                               (None, "nba_derive"), (None, "nba_bio_backfill")):
        assert job_registry.get_handler(provider, job_type) is not None, job_type
    postseason = stats_jobs.NbaStatsCheckHandler().postseason_fn
    assert postseason(date(2026, 5, 1)) is True and postseason(date(2026, 11, 17)) is False


# ------------------------------------------------------------------ backfill plan and CLI

def test_backfill_with_the_feed_off_plans_only_derive_jobs():
    specs = scheduling.backfill_plan(2017, 2026, now=NOV, stats_enabled=False)
    assert [s[1] for s in specs] == ["nba_derive"] * 10
    assert [s[2] for s in specs] == [f"season:{y}" for y in range(2017, 2027)]
    assert all(s[0] is None for s in specs)


def test_backfill_with_the_feed_on_adds_season_and_per_team_jobs():
    specs = scheduling.backfill_plan(2017, 2026, now=NOV, stats_enabled=True)
    assert len(specs) == 10 * (1 + 10)  # derive + (4 season + 6 team units) for REG and PST
    one = [s for s in specs if "season:2024" in s[2]]
    assert {(s[1], s[2]) for s in one} >= {
        ("nba_derive", "season:2024"),
        ("nba_stats_season", "season:2024:REG:leaguedashteamstats"),
        ("nba_stats_season", "season:2024:PST:leaguedashplayerstats"),
        ("nba_stats_team_unit", "season:2024:REG:leaguedashlineups:team:all"),
        ("nba_stats_team_unit", "season:2024:PST:teamplayeronoffdetails:team:all"),
        ("nba_stats_team_unit", "season:2024:REG:shotchartdetail:team:all")}
    assert {s[0] for s in specs if s[1].startswith("nba_stats")} == {"nba_stats"}


def test_backfill_skips_the_current_postseason_until_it_opens():
    nov = scheduling.backfill_plan(2027, 2027, now=NOV, stats_enabled=True)
    assert not any(":PST:" in s[2] for s in nov)
    may = datetime(2027, 5, 1, 12, 0, 0)
    assert any(":PST:" in s[2] for s in scheduling.backfill_plan(2027, 2027, now=may, stats_enabled=True))


@pytest.mark.parametrize("first,last", [(2016, 2020), (2020, 2028), (2024, 2020), (1999, 1999)])
def test_backfill_rejects_labels_outside_the_range(first, last):
    with pytest.raises(ValueError):
        scheduling.backfill_plan(first, last, now=NOV, stats_enabled=False)


def test_cli_dry_run_opens_no_session(monkeypatch, capsys):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", boom_factory)
    assert scheduling.main(["backfill", "--from", "2024", "--to", "2026", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "dry run: 3 job(s)" in out and "season:2025" in out
    assert scheduling.main(["derive", "--season", "2026", "--dry-run"]) == 0


def test_cli_backfill_queues_derive_jobs_only_while_the_feed_is_off(factory, monkeypatch, capsys):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    assert scheduling.main(["backfill", "--from", "2024", "--to", "2026"]) == 0
    assert "queued 3, already queued 0" in capsys.readouterr().out
    assert [r[1:3] for r in nba_rows(factory)] == [("nba_derive", f"season:{y}") for y in (2024, 2025, 2026)]
    assert scheduling.main(["backfill", "--from", "2024", "--to", "2026"]) == 0
    assert "queued 0, already queued 3" in capsys.readouterr().out


def test_cli_backfill_adds_stats_jobs_only_when_the_feed_is_on(factory, monkeypatch):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    assert scheduling.main(["backfill", "--from", "2025", "--to", "2025"]) == 0
    rows = nba_rows(factory)
    assert len(rows) == 11 and sum(1 for r in rows if r[0] == "nba_stats") == 10


def test_cli_derive_queues_a_single_job(factory, monkeypatch, capsys):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(settings, "nba_stats_enabled", True)  # derive never queues stats jobs
    assert scheduling.main(["derive", "--season", "2026"]) == 0
    assert [r[1:3] for r in nba_rows(factory)] == [("nba_derive", "season:2026")]


@pytest.mark.parametrize("argv", [["backfill", "--from", "2016"], ["backfill", "--to", "2099"],
                                  ["derive", "--season", "1990"], ["derive"], ["nope"],
                                  ["derive", "--season", "20x6"]])
def test_cli_rejects_bad_arguments_without_touching_the_database(argv, monkeypatch):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", boom_factory)
    assert scheduling.main(argv) == 2


# ------------------------------------------------------------------ main.py wiring (default off)

class FakeSched:
    def __init__(self):
        self.jobs = {}

    def add_job(self, fn, trigger, id=None, **kw):
        self.jobs[id] = (fn, trigger, kw)


def test_default_settings_schedule_no_nba_job():
    s = FakeSched()
    main._register_core_jobs(s)
    assert not [j for j in s.jobs if j.startswith("nba")]


def test_default_startup_makes_no_network_call_and_queues_nothing(factory, monkeypatch):
    """The startup path with shipped defaults: load handlers, register jobs, run every wrapper."""
    def no_network(*a, **k):
        raise AssertionError("network call attempted at startup")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", boom_factory)  # a disabled job must not open a session
    main._load_provider_layer()
    s = FakeSched()
    main._register_core_jobs(s)
    assert not [j for j in s.jobs if j.startswith("nba")]
    assert main._enqueue_nba_stats_check() is None
    assert main._enqueue_nba_derive() is None
    assert nba_rows(factory) == []


def test_nba_jobs_register_only_for_their_own_switch(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    s = FakeSched()
    main._register_core_jobs(s)
    assert [j for j in s.jobs if j.startswith("nba")] == ["nba_stats_check"]
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    monkeypatch.setattr(settings, "nba_bio_backfill_enabled", True)
    s = FakeSched()
    main._register_core_jobs(s)
    assert [j for j in s.jobs if j.startswith("nba")] == ["nba_derive"]
    monkeypatch.setattr(settings, "nba_derive_enabled", True)
    s = FakeSched()
    main._register_core_jobs(s)
    assert [j for j in s.jobs if j.startswith("nba")] == ["nba_derive"]


def test_enabled_nba_jobs_are_daily_cron_and_leader_gated(monkeypatch):
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    monkeypatch.setattr(settings, "nba_derive_enabled", True)
    s = FakeSched()
    main._register_core_jobs(s)
    for jid, name in (("nba_stats_check", "_enqueue_nba_stats_check"), ("nba_derive", "_enqueue_nba_derive")):
        fn, trigger, kw = s.jobs[jid]
        assert trigger == "cron" and kw["timezone"] == "UTC"
        assert kw["max_instances"] == 1 and kw["coalesce"] is True and kw["replace_existing"] is True
        assert fn.__name__ == name and hasattr(fn, "__wrapped__")
    assert main.NBA_STATS_CHECK_JOB_OPTIONS["id"] == "nba_stats_check"
    assert main.NBA_DERIVE_JOB_OPTIONS["id"] == "nba_derive"


def test_wrappers_enqueue_when_enabled(factory, monkeypatch):
    import src.core.database as database
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(settings, "nba_derive_enabled", True)
    monkeypatch.setattr(season, "in_season", lambda now=None: True)  # the real clock may be paused months
    assert main._enqueue_nba_derive() == ["nba_derive"]
    assert [r[1:3] for r in nba_rows(factory)] == [("nba_derive", f"season:{season.current_label()}")]


def test_handlers_registered_by_load_provider_layer():
    main._load_provider_layer()
    assert job_registry.get_handler("nba_stats", "nba_stats_check") is not None
    assert job_registry.get_handler(None, "nba_derive") is not None
    assert job_registry.get_handler(None, "nba_bio_backfill") is not None


def test_router_is_mounted_under_analytics_nba():
    paths = set(main.app.openapi()["paths"])
    assert "/analytics/nba/teams" in paths
    assert "/analytics/nba/players/{espn_id}/advanced" in paths
    assert "/analytics/nba/pins" in paths
