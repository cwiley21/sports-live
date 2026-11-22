"""stats.nba.com job handlers through the real job runner: defer, fail visibly, resume, apply. Offline."""
import asyncio
import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from src.config.settings import settings
from src.ingest.parse_util import fold_name
from src.jobs import registry as job_registry
from src.jobs import runner
from src.jobs.registry import BudgetRefused, JobContext
from src.models import AnalyticsValue, Player, ProviderHealth, ProviderIdLink, ProviderJob
from src.nba_analytics import stats_jobs as sj
from src.nba_analytics import stats_writers as writers
from src.nba_analytics import teams
from src.nba_analytics.models import NbaLineupSeason, NbaShot, NbaShotLeagueZone
from src.providers import registry as provider_registry
from src.providers.base import ProviderThrottled, ProviderTransientError
from src.providers.stats_nba.adapter import StatsNbaAdapter, team_ids
from src.providers.stats_nba.http import StatsNbaBlocked
from tests._pgdb import pg_engine, session_factory

T0 = datetime(2026, 11, 17, 12, 0, 0)  # label 2027 is the current season in November 2026
SEASON_TEAMS = "season:2026:REG:leaguedashteamstats"
SEASON_PLAYERS = "season:2026:REG:leaguedashplayerstats"
LINEUPS = "season:2026:REG:leaguedashlineups:team:all"
ONOFF = "season:2026:REG:teamplayeronoffdetails:team:all"
SHOTS = "season:2026:REG:shotchartdetail:team:all"
MIA = "1610612748"


@pytest.fixture(autouse=True)
def state(monkeypatch):
    provider_registry.restore_state({"specs": {}, "aliases": {}, "loaded": False})
    provider_registry.ensure_loaded()
    saved = job_registry.snapshot_state()
    sj.register_stats_handlers()
    # the shipped default is off; the runner skips disabled providers, so pin it on for these tests
    monkeypatch.setattr(settings, "nba_stats_enabled", True)
    yield
    job_registry.restore_state(saved)


@pytest.fixture
def factory():
    return session_factory(pg_engine())


def enqueue(factory, job_type, partition, now=T0):
    with factory() as db:
        job, _ = runner.enqueue_job(db, "nba_stats", job_type, partition, now=now,
                                    max_attempts=sj.NBA_STATS_MAX_ATTEMPTS)
        db.commit()
        return job.id


def run(factory, now=T0, max_jobs=5):
    return asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: now, max_jobs=max_jobs))


def job(factory, jid):
    with factory() as db:
        return db.get(ProviderJob, jid)


def count(factory, model):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def patch_adapter(monkeypatch, **fns):
    """Replace the adapter's network methods; everything else (cursor logic, dispatch) is real."""
    for name, fn in fns.items():
        monkeypatch.setattr(StatsNbaAdapter, name, fn)


def raising(exc):
    async def boom(self, *args, **kwargs):
        raise exc
    return boom


# ------------------------------------------------------------------ registration

def test_register_stats_handlers_is_idempotent():
    sj.register_stats_handlers()
    sj.register_stats_handlers()
    keys = {k for k in job_registry.registered_job_types() if k[0] == "nba_stats"}
    assert keys == {("nba_stats", sj.JOB_SEASON), ("nba_stats", sj.JOB_TEAM_UNIT),
                    ("nba_stats", sj.JOB_IDENTITY), ("nba_stats", sj.JOB_CHECK)}


def test_job_type_names():
    assert (sj.JOB_SEASON, sj.JOB_TEAM_UNIT, sj.JOB_IDENTITY, sj.JOB_CHECK) == (
        "nba_stats_season", "nba_stats_team_unit", "nba_stats_identity", "nba_stats_check")


# ------------------------------------------------------------------ throttle and block

def test_defer_on_throttle(factory, monkeypatch):
    patch_adapter(monkeypatch, _season_rows=raising(ProviderThrottled("slow down")))
    jid = enqueue(factory, sj.JOB_SEASON, SEASON_TEAMS)
    assert run(factory) == 1
    j = job(factory, jid)
    assert j.status == "queued" and j.attempts == 0  # no attempt consumed
    assert j.run_after == T0 + timedelta(seconds=30)
    with factory() as db:
        assert db.get(ProviderHealth, ("nba_stats", sj.JOB_SEASON)) is None  # a throttle is not a failure


def test_fetch_converts_throttle_to_budget_refused():
    class Ctx(JobContext):
        async def fetch_provider(self, operation, **inputs):
            raise ProviderThrottled("429")

    ctx = Ctx(job_id=1, provider="nba_stats", job_type=sj.JOB_SEASON, partition_key=SEASON_TEAMS,
              cursor={}, attempts=1, now=lambda: T0, owner="x")
    with pytest.raises(BudgetRefused) as err:
        asyncio.run(sj.NbaStatsSeasonHandler().fetch(ctx))
    assert err.value.retry_after_seconds == 30


@pytest.mark.parametrize("exc", [StatsNbaBlocked("HTTP 403"), ProviderTransientError("timeout"),
                                 ValueError("stats.nba.com response is missing a required header")])
def test_fail_on_block(factory, monkeypatch, exc):
    patch_adapter(monkeypatch, _season_rows=raising(exc))
    jid = enqueue(factory, sj.JOB_SEASON, SEASON_TEAMS)
    run(factory)
    j = job(factory, jid)
    assert (j.status, j.attempts, j.max_attempts) == ("failed", 1, 1)
    assert type(exc).__name__ in j.last_error
    with factory() as db:
        health = db.get(ProviderHealth, ("nba_stats", sj.JOB_SEASON))
        assert health.consecutive_failures == 1 and type(exc).__name__ in health.last_error
    assert run(factory, now=T0 + timedelta(hours=1)) == 0  # one attempt per run, never auto-retried


def test_wrong_partition_for_handler_fails_without_request(factory, monkeypatch):
    calls = []

    async def seen(self, *a, **k):
        calls.append(1)
        return []

    patch_adapter(monkeypatch, _season_rows=seen, _team_rows=seen, _identity_rows=seen)
    jid = enqueue(factory, sj.JOB_SEASON, LINEUPS)
    jid2 = enqueue(factory, sj.JOB_IDENTITY, SEASON_TEAMS)
    run(factory)
    assert job(factory, jid).status == "failed" and job(factory, jid2).status == "failed"
    assert not calls


# ------------------------------------------------------------------ team units: cursor, apply, atomicity

def _lineup_rows(team_id):
    return [{"kind": "lineup", "nba_team_id": team_id, "group_id": f"-{team_id}-1-", "group_name": "A - B",
             "player_ids": [team_id, "1"], "gp": 10, "min": 50.0, "off_rating": 110.0, "def_rating": 105.0,
             "net_rating": 5.0}]


def test_cursor_resume(factory, monkeypatch):
    ids = team_ids()
    fetched, broken = [], {"at": ids[3]}

    async def team_rows(self, part, team_id, request_context):
        if team_id == broken["at"]:
            raise StatsNbaBlocked("HTTP 403")
        fetched.append(team_id)
        return _lineup_rows(team_id)

    patch_adapter(monkeypatch, _team_rows=team_rows)
    jid = enqueue(factory, sj.JOB_TEAM_UNIT, LINEUPS)
    run(factory)
    j = job(factory, jid)
    cursor = json.loads(j.cursor_json)
    assert j.status == "failed" and cursor["team_index"] == 3 and fetched == ids[:3]
    assert cursor["team_report"] == {"upserted": 3}  # counters accumulated through merge_job_state
    assert count(factory, NbaLineupSeason) == 3

    broken["at"] = None
    with factory() as db:
        runner.retry_job(db, jid, now=T0 + timedelta(hours=1))
    run(factory, now=T0 + timedelta(hours=1))
    j = job(factory, jid)
    cursor = json.loads(j.cursor_json)
    assert j.status == "succeeded" and cursor["team_index"] == 30
    assert fetched == ids  # resumed at team 3: each team fetched exactly once
    assert cursor["team_report"] == {"upserted": 30} and cursor["teams"] == ids
    assert count(factory, NbaLineupSeason) == 30
    with factory() as db:
        assert db.get(ProviderHealth, ("nba_stats", sj.JOB_TEAM_UNIT)).consecutive_failures == 0


def test_shots_and_zones_apply_and_refetch_adds_nothing(factory, monkeypatch):
    def shots(team_id):
        return [{"kind": "shot", "nba_team_id": team_id, "nba_player_id": "1000001", "game_id": "0022500001",
                 "game_event_id": int(team_id) - 1610612700, "loc_x": 1, "loc_y": 2, "made": True, "shot_type": "3PT Field Goal",
                 "zone_basic": "Above the Break 3", "zone_area": "Center(C)", "zone_range": "24+ ft.",
                 "distance_ft": 25},
                {"kind": "shot_league_zone", "zone_basic": "Above the Break 3", "fga": 400, "fgm": 140,
                 "fg_pct": 0.35}]

    async def team_rows(self, part, team_id, request_context):
        return shots(team_id)

    patch_adapter(monkeypatch, _team_rows=team_rows)
    jid = enqueue(factory, sj.JOB_TEAM_UNIT, SHOTS)
    run(factory)
    j = job(factory, jid)
    assert j.status == "succeeded"
    assert count(factory, NbaShot) == 30  # one shot per team (event id differs per team)
    assert count(factory, NbaShotLeagueZone) == 1
    report = json.loads(j.cursor_json)["team_report"]
    assert report["inserted"] == 30 and report["zones_upserted"] == 30

    jid2 = enqueue(factory, sj.JOB_TEAM_UNIT, SHOTS, now=T0 + timedelta(days=1))
    run(factory, now=T0 + timedelta(days=1))
    assert json.loads(job(factory, jid2).cursor_json)["team_report"]["inserted"] == 0
    assert count(factory, NbaShot) == 30


def test_apply_failure_rolls_back_rows_and_cursor_together(factory, monkeypatch):
    def broken_zones(*args, **kwargs):
        raise RuntimeError("zone write failed")

    async def team_rows(self, part, team_id, request_context):
        return [{"kind": "shot", "nba_team_id": team_id, "nba_player_id": "1000001", "game_id": "g",
                 "game_event_id": 1, "made": True}]

    patch_adapter(monkeypatch, _team_rows=team_rows)
    monkeypatch.setattr(writers, "write_league_zones", broken_zones)
    jid = enqueue(factory, sj.JOB_TEAM_UNIT, SHOTS)
    run(factory)
    j = job(factory, jid)
    assert j.status == "failed" and "zone write failed" in j.last_error
    assert count(factory, NbaShot) == 0  # the shot insert and the cursor advance were one transaction
    assert not j.cursor_json  # still unstarted: nothing half-saved


def test_onoff_unit_writes_values_for_linked_players(factory, monkeypatch):
    with factory() as db:
        db.add(ProviderIdLink(provider="nba_stats", sport="nba", entity_type="player", provider_key="1000001",
                              internal_key="espn:A1", status="auto", match_rule="exact_profile"))
        db.commit()

    async def team_rows(self, part, team_id, request_context):
        if team_id != MIA:
            return []
        return [{"kind": "onoff", "nba_team_id": MIA, "nba_player_id": "1000001", "on_min": 900.0,
                 "on_net": 4.0, "off_min": 1500.0, "off_net": -1.0},
                {"kind": "onoff", "nba_team_id": MIA, "nba_player_id": "1000002", "on_min": 100.0,
                 "on_net": 1.0, "off_min": 2000.0, "off_net": 0.0}]

    patch_adapter(monkeypatch, _team_rows=team_rows)
    jid = enqueue(factory, sj.JOB_TEAM_UNIT, ONOFF)
    run(factory)
    report = json.loads(job(factory, jid).cursor_json)["team_report"]
    assert report == {"new": 3, "skipped_unlinked": 1}
    with factory() as db:
        diff = db.scalars(select(AnalyticsValue).where(AnalyticsValue.metric_key == "onoff_diff")).one()
        assert (diff.entity_key, diff.value_num, diff.sample_size, diff.source_key) == ("espn:A1", 5.0, 900, "nba_stats")
        assert diff.job_id == jid  # provenance on every value


# ------------------------------------------------------------------ season units

def _app_player(db, espn_id, name, birth, team="14", abbr="MIA", pos="PG"):
    db.add(Player(espn_id=espn_id, sport="nba", name=name, search_name=fold_name(name), position_abbr=pos,
                  birth_date=birth, current_team_id=team, current_team_abbr=abbr))


def test_season_team_unit_writes_values(factory, monkeypatch):
    async def season_rows(self, part, request_context):
        return [{"kind": "team_advanced", "nba_team_id": MIA, "gp": 10, "min": 2400.0, "poss": 1000.0,
                 "off_rating": 114.0, "def_rating": 111.0, "net_rating": 3.0, "pace": 98.0, "efg_pct": 0.54,
                 "ts_pct": 0.58, "tov_pct": 0.13},
                {"kind": "team_four_factors", "nba_team_id": MIA, "opp_efg_pct": 0.5, "opp_tov_pct": 0.14}]

    patch_adapter(monkeypatch, _season_rows=season_rows)
    jid = enqueue(factory, sj.JOB_SEASON, SEASON_TEAMS)
    run(factory)
    j = job(factory, jid)
    assert j.status == "succeeded", j.last_error
    assert json.loads(j.cursor_json)["season_report"] == {"new": 8}
    with factory() as db:
        rows = db.scalars(select(AnalyticsValue)).all()
        assert {r.period_key for r in rows} == {"2026"} and {r.job_id for r in rows} == {jid}


def test_season_players_skip_unlinked_and_queue_identity_lookup(factory, monkeypatch):
    with factory() as db:
        _app_player(db, "A1", "Fixture Player One", date(1999, 2, 28))
        _app_player(db, "A9", "Fixture Player Nine", None)
        db.add(ProviderIdLink(provider="nba_stats", sport="nba", entity_type="player", provider_key="1000001",
                              internal_key="espn:A1", status="auto", match_rule="exact_profile"))
        db.commit()

    def player(pid, name):
        return {"kind": "player_advanced", "nba_player_id": pid, "name": name, "nba_team_id": MIA, "gp": 10,
                "min": 500.0, "ts_pct": 0.6, "efg_pct": 0.55, "usg_pct": 0.22, "ast_pct": 0.2, "tov_pct": 0.1}

    async def season_rows(self, part, request_context):
        return [player("1000001", "Fixture Player One"), player("1000009", "Fixture Player Nine"),
                player("1000010", "Unknown Stranger")]

    patch_adapter(monkeypatch, _season_rows=season_rows)
    jid = enqueue(factory, sj.JOB_SEASON, SEASON_PLAYERS)
    run(factory, max_jobs=1)
    report = json.loads(job(factory, jid).cursor_json)["season_report"]
    assert report == {"new": 5, "skipped_unlinked": 2, "identity_jobs_queued": 1}
    with factory() as db:
        children = db.scalars(select(ProviderJob).where(ProviderJob.job_type == sj.JOB_IDENTITY)).all()
        assert [(c.provider, c.partition_key, c.status, c.max_attempts) for c in children] == [
            ("nba_stats", "identity:player:1000009", "queued", 1)]
        assert db.scalar(select(func.count()).select_from(ProviderIdLink)) == 1  # no name-only link made


def test_recent_identity_lookup_is_not_queued_again(factory, monkeypatch):
    with factory() as db:
        _app_player(db, "A9", "Fixture Player Nine", None)
        db.add(ProviderJob(provider="nba_stats", job_type=sj.JOB_IDENTITY, partition_key="identity:player:1000009",
                           status="succeeded", attempts=1, max_attempts=1, run_after=T0,
                           finished_at=T0 - timedelta(days=2), created_at=T0, updated_at=T0))
        db.commit()

    async def season_rows(self, part, request_context):
        return [{"kind": "player_advanced", "nba_player_id": "1000009", "name": "Fixture Player Nine",
                 "nba_team_id": MIA, "gp": 1, "min": 10.0, "ts_pct": 0.5, "efg_pct": 0.5, "usg_pct": 0.2,
                 "ast_pct": 0.1, "tov_pct": 0.1}]

    patch_adapter(monkeypatch, _season_rows=season_rows)
    jid = enqueue(factory, sj.JOB_SEASON, SEASON_PLAYERS)
    run(factory, max_jobs=1)
    assert json.loads(job(factory, jid).cursor_json)["season_report"] == {
        "skipped_unlinked": 1, "identity_jobs_queued": 0}


# ------------------------------------------------------------------ identity

def _info(pid, name, birth, team=MIA):
    return [{"kind": "player_info", "nba_player_id": pid, "name": name, "birthdate": birth,
             "position": "Guard", "nba_team_id": team}]


def _known_teams(db):
    for t in teams.TEAM_INFO.values():
        _app_player(db, f"T{t.id}", f"Placeholder {t.abbr}", None, team=t.id, abbr=t.abbr, pos="NA")


def test_identity_job_links_exact_profile(factory, monkeypatch):
    with factory() as db:
        _known_teams(db)
        _app_player(db, "A1", "Fixture Player One", date(1999, 2, 28))
        db.commit()

    async def identity_rows(self, part, request_context):
        return _info(part.player_id, "Fixture Player One", date(1999, 2, 28))

    patch_adapter(monkeypatch, _identity_rows=identity_rows)
    jid = enqueue(factory, sj.JOB_IDENTITY, "identity:player:1000001")
    run(factory)
    j = job(factory, jid)
    assert j.status == "succeeded", j.last_error
    report = json.loads(j.cursor_json)["identity_report"]
    assert report["linked"] == 1 and report["awaiting_bio"] == 0
    with factory() as db:
        assert writers.resolve_player_key(db, "1000001") == "espn:A1"


def test_identity_job_counts_awaiting_bio_and_never_links_by_name(factory, monkeypatch):
    with factory() as db:
        _known_teams(db)
        _app_player(db, "A4", "Fixture Player Four", None)
        db.commit()

    async def identity_rows(self, part, request_context):
        return _info(part.player_id, "Fixture Player Four", date(1999, 2, 28))

    patch_adapter(monkeypatch, _identity_rows=identity_rows)
    jid = enqueue(factory, sj.JOB_IDENTITY, "identity:player:1000004")
    run(factory)
    report = json.loads(job(factory, jid).cursor_json)["identity_report"]
    assert report["linked"] == 0 and report["awaiting_bio"] == 1
    with factory() as db:
        assert writers.resolve_player_key(db, "1000004") is None


# ------------------------------------------------------------------ daily check

def _children(factory):
    with factory() as db:
        rows = db.scalars(select(ProviderJob).where(ProviderJob.job_type != sj.JOB_CHECK)
                          .order_by(ProviderJob.job_type, ProviderJob.partition_key)).all()
        return [(r.job_type, r.partition_key, r.max_attempts) for r in rows]


def _no_network(monkeypatch):
    async def never(self, *a, **k):
        raise AssertionError("the check handler must not touch the network")

    patch_adapter(monkeypatch, fetch_analytics=never)


def test_check_enqueues_regular_season_children_only_by_default(factory, monkeypatch):
    _no_network(monkeypatch)
    jid = enqueue(factory, sj.JOB_CHECK, sj.CHECK_PARTITION)
    run(factory, max_jobs=1)
    assert job(factory, jid).status == "succeeded"
    assert _children(factory) == [
        (sj.JOB_SEASON, "season:2027:REG:leaguedashplayerstats", 1),
        (sj.JOB_SEASON, "season:2027:REG:leaguedashteamstats", 1),
        (sj.JOB_TEAM_UNIT, "season:2027:REG:leaguedashlineups:team:all", 1),
        (sj.JOB_TEAM_UNIT, "season:2027:REG:shotchartdetail:team:all", 1),
        (sj.JOB_TEAM_UNIT, "season:2027:REG:teamplayeronoffdetails:team:all", 1)]
    assert json.loads(job(factory, jid).cursor_json)["check_report"] == {"queued": 5, "skipped_recent": 0, "runs": 1}


def test_check_adds_postseason_units_when_postseason_fn_says_so(factory, monkeypatch):
    _no_network(monkeypatch)
    seen = []

    def in_postseason(day):
        seen.append(day)
        return True

    monkeypatch.setattr(sj.NbaStatsCheckHandler, "postseason_fn", staticmethod(in_postseason))
    enqueue(factory, sj.JOB_CHECK, sj.CHECK_PARTITION)
    run(factory, max_jobs=1)
    parts = [p for _, p, _ in _children(factory)]
    assert len(parts) == 10 and sum(":PST:" in p for p in parts) == 5
    assert seen == [date(2026, 11, 17)]


def test_check_is_a_noop_when_disabled(factory, monkeypatch):
    _no_network(monkeypatch)
    jid = enqueue(factory, sj.JOB_CHECK, sj.CHECK_PARTITION)
    # the runner would not claim a disabled provider's job, so drive the handler directly
    monkeypatch.setattr(settings, "nba_stats_enabled", False)
    unit = sj.FetchedUnit(payload={"rows": []}, next_cursor={}, done=True)
    ctx = JobContext(job_id=jid, provider="nba_stats", job_type=sj.JOB_CHECK, partition_key=sj.CHECK_PARTITION,
                     cursor={}, attempts=1, now=lambda: T0, owner="x")
    with factory() as db:
        sj.NbaStatsCheckHandler().apply(ctx, db, unit)
        db.commit()
    assert _children(factory) == []


def test_check_uses_the_injected_enqueue_and_skips_recent_successes(factory, monkeypatch):
    _no_network(monkeypatch)
    calls = []

    def recording(db, job_type, partition, now):
        calls.append((job_type, partition))
        return True

    monkeypatch.setattr(sj.NbaStatsCheckHandler, "enqueue_fn", staticmethod(recording))
    with factory() as db:
        db.add(ProviderJob(provider="nba_stats", job_type=sj.JOB_SEASON,
                           partition_key="season:2027:REG:leaguedashteamstats", status="succeeded", attempts=1,
                           max_attempts=1, run_after=T0, finished_at=T0 - timedelta(hours=2), created_at=T0,
                           updated_at=T0))
        db.commit()
    jid = enqueue(factory, sj.JOB_CHECK, sj.CHECK_PARTITION)
    run(factory, max_jobs=1)
    assert len(calls) == 4 and (sj.JOB_SEASON, "season:2027:REG:leaguedashteamstats") not in calls
    assert json.loads(job(factory, jid).cursor_json)["check_report"]["skipped_recent"] == 1


def test_enqueue_or_rearm_requeues_an_exhausted_failed_job_and_keeps_the_cursor(factory):
    with factory() as db:
        db.add(ProviderJob(provider="nba_stats", job_type=sj.JOB_TEAM_UNIT, partition_key=LINEUPS, status="failed",
                           attempts=1, max_attempts=1, run_after=T0, cursor_json='{"team_index": 4}',
                           last_error="x", created_at=T0, updated_at=T0))
        db.commit()
        assert sj.enqueue_or_rearm(db, sj.JOB_TEAM_UNIT, LINEUPS, T0) is True
        db.commit()
        db.expire_all()
        row = db.scalars(select(ProviderJob)).one()
        assert (row.status, row.attempts, row.last_error, row.cursor_json) == ("queued", 0, None, '{"team_index": 4}')


def test_check_rejects_an_unexpected_partition(factory, monkeypatch):
    _no_network(monkeypatch)
    jid = enqueue(factory, sj.JOB_CHECK, "check:other")
    run(factory, max_jobs=1)
    assert job(factory, jid).status == "failed"


def test_cursor_label():
    handler = sj.NbaStatsTeamUnitHandler()
    assert handler.cursor_label({}) == "Not started"
    assert handler.cursor_label({"teams": ["1"] * 30, "team_index": 4}) == "Team 4 of 30"
