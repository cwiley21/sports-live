"""End-to-end Sportradar season import: scoping, idempotence, corrections, nulls (13-11)."""
import json

from sqlalchemy import func, select

from src.models import AnalyticsValue
from tests.sportradar_fixture_provider import REFERENCES, build_statistics
from tests.test_sportradar_jobs import (  # noqa: F401  (autouse state fixture and fx are shared)
    SEASON, SEEDED, KEY, enqueue, fx, job, make_factory, run, run_reference, state, value_rows)

LINKED_PLAYERS = {f"espn:A{t}{i}" for t, i in SEEDED}


def season(factory):
    jid = enqueue(factory, "sportradar_season", SEASON)
    run(factory)
    return jid


def count(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AnalyticsValue))


def test_season_values_scoped_to_linked_entities(fx, tmp_path):
    factory = make_factory(tmp_path)
    run_reference(factory)
    jid = season(factory)
    assert job(factory, jid).status == "succeeded"
    with factory() as db:
        rows = db.scalars(select(AnalyticsValue)).all()
    assert rows
    assert {r.source_key for r in rows} == {"sportradar"} and {r.period_key for r in rows} == {"2026"}
    assert all(r.sample_size is not None for r in rows if r.metric_key == "team_off_rating")
    team_keys = {r.entity_key for r in rows if r.entity_type == "team"}
    assert len(team_keys) == 30 and all(k.startswith("espn:") for k in team_keys)
    assert {r.entity_key for r in rows if r.entity_type == "player"} == LINKED_PLAYERS
    assert all(r.version == 1 and r.job_id == jid for r in rows)
    assert all(r.source_ref.startswith("seasons/2026/REG/teams/") and r.source_ref.endswith("/statistics")
               and "?" not in r.source_ref and KEY not in r.source_ref for r in rows)
    report = json.loads(job(factory, jid).cursor_json)["season_report"]
    assert report["written"] == len(rows) and report["unchanged"] == 0
    assert report["skipped_unlinked_players"] == 30 * 4 - len(LINKED_PLAYERS)


def test_second_identical_run_inserts_nothing(fx, tmp_path):
    factory = make_factory(tmp_path)
    run_reference(factory)
    season(factory)
    before = value_rows(factory)
    jid = season(factory)
    assert value_rows(factory) == before
    report = json.loads(job(factory, jid).cursor_json)["season_report"]
    assert report["written"] == 0 and report["unchanged"] == len(before)


def test_changed_source_value_inserts_version_two(fx, tmp_path, monkeypatch):
    from tests import sportradar_fixture_provider as prov
    factory = make_factory(tmp_path)
    run_reference(factory)
    season(factory)
    before = count(factory)
    real = prov.build_statistics
    target = REFERENCES[0]

    def patched(reference, season_year=2026):
        out = real(reference, season_year)
        if reference == target:
            out["own_record"]["total"]["offensive_rating"] = 150.5
        return out

    monkeypatch.setattr(prov, "build_statistics", patched)
    jid = season(factory)
    assert count(factory) == before + 1
    with factory() as db:
        changed = db.scalars(select(AnalyticsValue).where(AnalyticsValue.version == 2)).all()
    assert len(changed) == 1
    row = changed[0]
    assert (row.metric_key, row.entity_key, row.value_num, row.job_id) == ("team_off_rating", "espn:1", 150.5, jid)
    report = json.loads(job(factory, jid).cursor_json)["season_report"]
    assert report["written"] == 1


def test_null_stats_never_become_zero(fx, tmp_path):
    factory = make_factory(tmp_path)
    run_reference(factory)
    season(factory)
    with factory() as db:
        rows = db.scalars(select(AnalyticsValue)).all()
    by = {(r.metric_key, r.entity_key): r for r in rows}
    # fixture player index 2 has no usage_pct and index 3 no rim attempts; neither is linked here,
    # and linked players with usage present keep their real value.
    assert by[("usage_pct", "espn:A00")].value_num not in (None, 0.0)
    zeros = [r for r in rows if r.value_num == 0.0]
    assert zeros and {r.metric_key for r in zeros} <= {"pts_fast_break_pg"}
    assert build_statistics(REFERENCES[0])["players"][0]["average"]["fast_break_pts"] == 0


def test_pst_import_counts_teams_without_data(fx, tmp_path, monkeypatch):
    """WR-01: a PST job succeeds when some teams have no playoff statistics (HTTP 404)."""
    from tests.sportradar_fixture_provider import install_sportradar_fixtures, team_uuid
    factory = make_factory(tmp_path)
    run_reference(factory)
    install_sportradar_fixtures(monkeypatch, key=KEY, responses={
        f"/PST/teams/{team_uuid(r)}/statistics.json": (404, {"message": "not found"}) for r in REFERENCES[:10]})
    jid = enqueue(factory, "sportradar_season", "season:2025:PST")
    run(factory)
    assert job(factory, jid).status == "succeeded"
    report = json.loads(job(factory, jid).cursor_json)["season_report"]
    assert report["teams_without_data"] == 10
    with factory() as db:
        teams_stored = db.scalars(select(AnalyticsValue.entity_key).where(
            AnalyticsValue.entity_type == "team", AnalyticsValue.period_key == "2025:PST").distinct()).all()
    assert len(teams_stored) == 20
