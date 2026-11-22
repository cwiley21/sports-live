"""Offline end to end: fixture provider -> check/jobs -> rollups -> linking -> mirror -> API (12-16)."""
import asyncio
import csv
import gzip
import io
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import main
from src.analytics.nfl import queries as q
from src.api import nfl_players, nfl_teams
from src.config.settings import settings
from src.jobs import runner
from src.models import (
    AnalyticsValue, Game, NflverseAsset, NflverseFtnPlay, NflverseGame, NflverseNgs, NflversePlay,
    NflversePlayer, NflversePlayerStat, Player, ProviderHealth, ProviderIdLink, ProviderJob,
    ProviderLinkEvent,
)
from src.nflverse import jobs as nfl_jobs
from src.nflverse.teams import NFL_TEAM_ESPN_ID
from tests._admin_helpers import HDR, add_user, bearer, override_db
from tests._pgdb import file_engine, session_factory
from tests.nflverse_fixture_provider import FIXTURES, install_nflverse_fixtures

T0 = datetime(2026, 11, 10, 12, 0, 0)
RUN_AT = T0 + timedelta(hours=1)
QBS = {"00-0037834": "4361741", "00-0033077": "2577417", "00-0036389": "4040715", "00-0034869": "3912547"}
GAMES = {"2025_01_DAL_PHI": "401772510", "2025_01_SF_SEA": "401772831", "2025_02_NYG_DAL": "401772834"}
TABLES = (NflversePlay, NflverseFtnPlay, NflversePlayerStat, NflverseNgs, NflversePlayer, NflverseGame,
          AnalyticsValue, ProviderIdLink, ProviderLinkEvent)


def fixture_plays():
    text = gzip.open(FIXTURES / "pbp_2025_excerpt.csv.gz", "rt", encoding="utf-8").read()
    return list(csv.DictReader(io.StringIO(text)))


def num(value):
    return float(value) if value not in ("", None) else None


def seed_app(factory):
    with factory() as db:
        for gsis, espn in QBS.items():
            db.add(Player(espn_id=espn, sport="nfl", name=f"QB {espn}", search_name=f"qb {espn}",
                          position_abbr="QB"))
        for gid, espn in GAMES.items():
            _, _, away, home = gid.split("_")
            db.add(Game(espn_id=espn, sport="nfl", season=2025, game_date=datetime(2025, 9, 7),
                        home_team_id=NFL_TEAM_ESPN_ID[home], home_team_abbr=home,
                        away_team_id=NFL_TEAM_ESPN_ID[away], away_team_abbr=away,
                        state="post", completed=True))
        db.commit()


def run_jobs(factory, now=RUN_AT):
    """Run ticks until the queue is empty; the clock advances so run_after staggering is honoured."""
    total = 0
    for tick in range(40):
        at = now + timedelta(minutes=tick)
        ran = asyncio.run(runner.run_provider_jobs_once(factory, now_fn=lambda: at, max_jobs=5))
        total += ran
        if not ran and tick > 1:
            return total
    return total


def pipeline(factory, now=RUN_AT):
    nfl_jobs.enqueue_nflverse_check(factory, now=now)
    return run_jobs(factory, now)


def counts(factory):
    with factory() as db:
        return [db.scalar(select(func.count()).select_from(m)) for m in TABLES]


@pytest.fixture
def world(tmp_path, monkeypatch):
    install_nflverse_fixtures(monkeypatch, tmp_path / "data")
    monkeypatch.setattr(settings, "nflverse_enabled", True)
    monkeypatch.setattr(settings, "auth_dev_bypass", False)
    monkeypatch.setattr(settings, "nflverse_unit_rows", 80)
    for mod in (nfl_players, nfl_teams):
        monkeypatch.setattr(mod, "utcnow", lambda: RUN_AT + timedelta(minutes=5))
    nfl_jobs.register()
    engine = file_engine(tmp_path)
    factory = session_factory(engine)
    seed_app(factory)
    override_db(main.app, factory)
    q.clear_cohort_cache()
    yield factory, TestClient(main.app)
    main.app.dependency_overrides.clear()
    q.clear_cohort_cache()
    engine.dispose()


def test_import_twice_leaves_everything_identical(world):
    factory, _ = world
    assert pipeline(factory) > 5
    first = counts(factory)
    assert all(c > 0 for c in counts(factory)[:6]) and first[6] > 0
    with factory() as db:
        states = {(a.dataset, a.partition): a.state for a in db.scalars(select(NflverseAsset))}
        failed = db.scalars(select(ProviderJob).where(ProviderJob.status == "failed")).all()
    assert failed == [] and states[("pbp", "2025")] == "active" and states[("ref", "all")] == "active"
    pipeline(factory, RUN_AT + timedelta(days=1))  # the second import: nothing changed upstream
    assert counts(factory) == first
    with factory() as db:  # a forced second swap of every dataset must not duplicate either
        for a in db.scalars(select(NflverseAsset)):
            a.sha256 = "0" * 64
        db.commit()
    pipeline(factory, RUN_AT + timedelta(days=2))
    assert counts(factory) == first


def test_unmatched_records_are_reported(world):
    factory, _ = world
    pipeline(factory)
    with factory() as db:
        report = json.loads(db.get(NflverseAsset, ("ref", "all")).report_json)["identity"]
        total_players = db.scalar(select(func.count()).select_from(NflversePlayer))
        total_games = db.scalar(select(func.count()).select_from(NflverseGame))
    p, g, t = report["player"], report["game"], report["team"]
    # fixture players whose ESPN id the app lacks are counted, not queued for review
    assert p["linked"] == len(QBS) and p["not_in_app"] >= 1
    assert sum(p[k] for k in ("linked", "quarantined", "outside_app_history", "not_in_app", "unchanged",
                              "conflict")) \
        == total_players
    assert g["linked"] == len(GAMES) and g["outside_app_history"] >= 1  # the 2016 game predates the app
    assert g["linked"] + g["quarantined"] + g["outside_app_history"] == total_games
    assert t["linked"] >= 5  # DAL PHI SF SEA NYG are known to the app through its games


PURDY, PURDY_ESPN = "00-0037834", "4361741"
PHI = NFL_TEAM_ESPN_ID["PHI"]
LEAKS = ("n_blitzers", "ftn_play_id", "githubusercontent", "sha256", "sig=", "last_error", PURDY)


def player_rows(client, **params):
    body = client.get(f"/analytics/nfl/players/{PURDY_ESPN}/advanced", params={"season": 2025, **params}).json()
    return body, {r["key"]: r for g in body["groups"] for r in g["rows"]}


def team_rows(client, team=PHI, **params):
    body = client.get(f"/analytics/nfl/teams/{team}", params={"season": 2025, **params}).json()
    return body, {r["key"]: r for grp in body["rows"].values() for r in grp}


def test_player_api_matches_independent_dropback_epa(world):
    factory, client = world
    pipeline(factory)
    plays = [p for p in fixture_plays() if p["id"] == PURDY and p["qb_dropback"] == "1"
             and p["qb_spike"] != "1" and p["two_point_attempt"] != "1" and p["qb_epa"] != ""]
    want = sum(float(p["qb_epa"]) for p in plays) / len(plays)
    body, rows = player_rows(client)
    row = rows["epa_per_dropback"]
    assert row["value"] == pytest.approx(want, abs=1e-9) and row["n"] == len(plays) > 20
    assert row["status"] == "usable" and body["has_usable_group"] is True
    usable = [r for r in rows.values() if r["status"] == "usable"]
    assert usable and all(r["source_as_of"] for r in usable)
    assert body["attribution"]["source_as_of"]
    assert not [k for k in LEAKS if k in json.dumps(body)]


def test_team_api_matches_independent_epa_per_play(world):
    factory, client = world
    pipeline(factory)
    plays = [p for p in fixture_plays() if p["play_type"] in ("pass", "run") and p["two_point_attempt"] != "1"
             and p["epa"] != ""]
    off = [float(p["epa"]) for p in plays if p["posteam"] == "PHI"]
    allowed = [float(p["epa"]) for p in plays if p["defteam"] == "PHI"]
    body, rows = team_rows(client)
    assert rows["team_off_epa_per_play"]["value"] == pytest.approx(sum(off) / len(off), abs=1e-9)
    assert rows["team_off_epa_per_play"]["n"] == len(off)
    assert rows["team_def_epa_per_play_allowed"]["value"] == pytest.approx(sum(allowed) / len(allowed), abs=1e-9)
    assert body["has_usable_data"] is True and not [k for k in LEAKS if k in json.dumps(body)]
    assert {t["abbr"] for t in body["teams"]} >= {"PHI", "DAL", "SF", "SEA"}


def test_import_report_endpoint_lists_assets_and_identity(world):
    factory, client = world
    pipeline(factory)
    with factory() as db:
        admin = bearer(db, add_user(db, "boss", roles=("admin",)))
    body = client.get("/analytics/nfl/admin/import-report", headers={**admin, **HDR}).json()
    keys = {(a["dataset"], a["partition"]) for a in body["assets"]}
    assert {("pbp", "2025"), ("ref", "all"), ("ngs", "all"), ("stats", "2025")} <= keys
    assert body["identity"]["player"]["linked"] == len(QBS)
    assert not [k for k in LEAKS if k in json.dumps(body)]


def test_stale_check_and_failed_other_partition(world, monkeypatch):
    factory, client = world
    pipeline(factory)
    _, rows = player_rows(client)
    assert rows["epa_per_dropback"]["status"] == "usable"
    with factory() as db:  # a failed backfill of ANOTHER season does not touch 2025
        db.add(ProviderJob(provider="nflverse", job_type="nflverse_pbp", partition_key="pbp:2024",
                           status="failed", run_after=RUN_AT))
        db.commit()
    assert player_rows(client)[1]["epa_per_dropback"]["status"] == "usable"
    with factory() as db:  # a failed refresh of 2025 keeps its live generation usable (HI-03)
        db.add(ProviderJob(provider="nflverse", job_type="nflverse_pbp", partition_key="pbp:2025",
                           status="failed", run_after=RUN_AT))
        db.commit()
    assert player_rows(client)[1]["epa_per_dropback"]["status"] == "usable"
    with factory() as db:
        for job in db.scalars(select(ProviderJob).where(ProviderJob.status == "failed")):
            db.delete(job)
        db.commit()
    later = RUN_AT + timedelta(days=settings.nflverse_stale_after_days + 1)
    for mod in (nfl_players, nfl_teams):
        monkeypatch.setattr(mod, "utcnow", lambda: later)
    q.clear_cohort_cache()
    body, rows = player_rows(client)
    assert rows["epa_per_dropback"]["status"] == "stale" and body["has_usable_group"] is False
    assert team_rows(client)[1]["team_off_epa_per_play"]["status"] == "stale"
    with factory() as db:
        assert db.get(ProviderHealth, ("nflverse", "nflverse_check")).last_success_at is not None


def test_post_hidden_and_both_equals_reg_without_post_rows(world):
    factory, client = world
    pipeline(factory)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(NflversePlay).where(NflversePlay.season_type == "POST")) == 0
    post_body, post_rows = player_rows(client, season_type="POST")
    assert post_body["has_usable_group"] is False
    assert not [r for r in post_rows.values() if r["status"] == "usable"]
    _, reg = player_rows(client, season_type="REG")
    _, both = player_rows(client, season_type="BOTH")
    for key in ("epa_per_dropback", "success_rate_dropback", "cpoe", "adot"):
        assert both[key]["value"] == reg[key]["value"] and both[key]["n"] == reg[key]["n"], key
    t_post = client.get(f"/analytics/nfl/teams/{PHI}", params={"season": 2025, "season_type": "POST"}).json()
    assert t_post["has_usable_data"] is False
