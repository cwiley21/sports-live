"""mirror_season: append-only Season values for linked players and all teams, idempotent."""
from tests._pgdb import pg_engine

import dataclasses
import math
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from src.analytics.nfl import mirror, queries as q
from src.analytics.nfl import team_queries as tq
from src.models import (
    AnalyticsValue, NflverseNgs, NflversePlayerGame, NflversePlayerStat, NflverseTeamGame,
    ProviderIdLink,
)
from tests.test_nflverse_player_queries import NOW, league as player_league
from tests.test_nflverse_team_queries import CODES, ESPN, assets as team_assets, seed as team_seed

LATER = NOW + timedelta(hours=2)
LINKED = {"Q1": "1001", "Q3": "1003", "W1": "3001", "W2": "3002", "R0": "2001"}


@pytest.fixture
def db():
    engine = pg_engine()

    s = sessionmaker(bind=engine, expire_on_commit=False)()
    q.clear_cohort_cache()
    player_league(s)
    team_seed(s)
    team_assets(s)
    for gsis, espn in LINKED.items():
        s.add(ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player", provider_key=gsis,
                             internal_key=f"espn:{espn}", status="auto", match_rule="crosswalk_id"))
    s.commit()
    yield s
    s.close()


def values(db, key=None, entity=None):
    stmt = select(AnalyticsValue)
    if key:
        stmt = stmt.where(AnalyticsValue.metric_key == key)
    if entity:
        stmt = stmt.where(AnalyticsValue.entity_key == entity)
    return list(db.execute(stmt).scalars())


def count(db):
    return db.execute(select(func.count()).select_from(AnalyticsValue)).scalar()


def test_first_mirror_writes_linked_players_and_teams(db):
    res = mirror.mirror_season(db, 2025, now=NOW, job_id=None)
    db.commit()
    assert res.inserted == count(db) and res.unchanged == res.corrected == 0
    dropback = values(db, "epa_per_dropback")
    assert {v.entity_key for v in dropback} == {"espn:1001", "espn:1003"}
    v = next(v for v in dropback if v.entity_key == "espn:1003")
    assert v.scope == "season" and v.period_key == "2025" and v.source_key == "nflverse"
    assert v.entity_type == "player" and v.sample_size == 160 and v.value_num == pytest.approx(0.15)
    assert v.source_ref == "nflverse:pbp:2025" and v.available_at == NOW and v.version == 1
    off = values(db, "team_off_epa_per_play")
    assert len(off) == 32 and all(x.entity_key.startswith("espn:") and x.entity_type == "team" for x in off)
    assert {x.sample_size for x in off} == {480}


def test_second_run_writes_nothing(db):
    mirror.mirror_season(db, 2025, now=NOW)
    db.commit()
    before = count(db)
    res = mirror.mirror_season(db, 2025, now=LATER)
    db.commit()
    assert res.inserted == 0 and res.corrected == 0 and res.unchanged == before == count(db)


def test_only_changed_entities_get_a_correction(db):
    mirror.mirror_season(db, 2025, now=NOW)
    db.commit()
    row = db.execute(select(NflversePlayerGame).where(
        NflversePlayerGame.gsis_id == "Q3", NflversePlayerGame.week == 1)).scalar_one()
    row.sum_epa = row.sum_epa + 5.0
    db.commit()
    res = mirror.mirror_season(db, 2025, now=LATER)
    db.commit()
    assert res.corrected == 1 and res.inserted == 0
    changed = [v for v in values(db, "epa_per_dropback", "espn:1003") if v.version == 2]
    assert len(changed) == 1
    assert max(v.version for v in values(db)) == 2 and sum(v.version == 2 for v in values(db)) == 1


def test_unlinked_and_nonfinite_are_skipped_and_counted(db, monkeypatch):
    res = mirror.mirror_season(db, 2025, now=NOW)
    assert res.skipped_unlinked > 0 and res.skipped_nonfinite == 0
    assert not {v.entity_key for v in values(db, "epa_per_dropback")} & {"espn:Q0", "espn:1000"}
    assert len(values(db, "epa_per_dropback")) == 2  # Q0, Q2, Q4, Q5, QLOW are unlinked
    real = q.cohort_for

    def poisoned(*a, **k):
        coh = real(*a, **k)
        if a[1] == "cpoe":
            bad = dict(coh.all_values)
            bad["Q3"] = math.nan
            return dataclasses.replace(coh, all_values=bad)
        return coh
    monkeypatch.setattr(q, "cohort_for", poisoned)
    res = mirror.mirror_season(db, 2025, now=LATER)
    assert res.skipped_nonfinite == 1


def test_only_regular_season_is_mirrored(db):
    for i in range(1, 4):
        db.add(NflversePlayerGame(
            season=2025, season_type="POST", game_id=f"p{i:02d}", gsis_id="Q3", role="dropback", week=19 + i,
            game_date=datetime(2026, 1, 1) + timedelta(days=i), team="AAA", opp="BBB", n=50, sum_epa=500.0,
            n_epa=50, sum_succ=25, n_succ=50, sum_cpoe=50, n_cpoe=50, sum_air=400, n_air=50))
    db.commit()
    mirror.mirror_season(db, 2025, now=NOW)
    v = values(db, "epa_per_dropback", "espn:1003")[0]
    assert v.sample_size == 160 and v.value_num == pytest.approx(0.15)
    assert all(x.period_key == "2025" for x in values(db))


def test_published_and_ngs_values_and_samples(db):
    mirror.mirror_season(db, 2025, now=NOW)
    ts = values(db, "target_share", "espn:3001")[0]
    assert ts.value_num == pytest.approx(0.1) and ts.sample_size == 60 and ts.source_ref == "nflverse:stats:2025"
    assert {v.entity_key for v in values(db, "target_share")} == {"espn:3001", "espn:3002", "espn:2001"}
    assert len(values(db, "wopr")) == 2 and len(values(db, "air_yards_share")) == 2  # RB: share only
    sep = values(db, "ngs_separation")
    assert [(v.entity_key, v.sample_size) for v in sep] == [("espn:3001", 60)]
    assert sep[0].source_ref == "nflverse:ngs:all" and sep[0].value_num == pytest.approx(3.1)
    assert values(db, "ngs_yac_above_expectation")[0].sample_size == 40
    assert values(db, "ngs_time_to_throw") == [] and values(db, "ngs_ryoe_per_att") == []  # no NGS rows


def test_ryoe_before_2018_is_not_written(db):
    db.add(NflverseNgs(family="rushing", season=2017, season_type="REG", week=0, gsis_id="R0",
                       rush_attempts=100.0, rush_yards_over_expected_per_att=0.4))
    db.add(NflverseNgs(family="rushing", season=2025, season_type="REG", week=0, gsis_id="R0",
                       rush_attempts=100.0, rush_yards_over_expected_per_att=0.4))
    db.commit()
    mirror.mirror_season(db, 2017, now=NOW)
    assert values(db, "ngs_ryoe_per_att") == []
    mirror.mirror_season(db, 2025, now=NOW)
    ryoe = values(db, "ngs_ryoe_per_att")
    assert len(ryoe) == 1 and ryoe[0].sample_size == 100 and ryoe[0].entity_key == "espn:2001"


def test_team_blitz_only_from_2022_and_matches_team_api(db):
    mirror.mirror_season(db, 2025, now=NOW)
    blitz = values(db, "team_def_blitz_rate")
    assert len(blitz) == 32 and all(v.source_ref == "nflverse:ftn:2025" for v in blitz)
    code = CODES[10]
    page = tq.build_team_page(db, ESPN[code], 2025, "REG", "season", now=NOW)
    api = next(r for r in page["rows"]["charting"] if r["key"] == "team_def_blitz_rate")
    mine = next(v for v in blitz if v.entity_key == f"espn:{ESPN[code]}")
    assert mine.value_num == pytest.approx(api["value"]) and mine.sample_size == api["n"]
    team_seed(db, season=2021)  # FTN charting did not exist yet: no blitz mirrored
    db.commit()
    mirror.mirror_season(db, 2021, now=NOW)
    assert not [v for v in values(db, "team_def_blitz_rate") if v.period_key == "2021"]
    assert [v for v in values(db, "team_off_epa_per_play") if v.period_key == "2021"]


def test_published_correction_versions_only_changed_values(db):
    mirror.mirror_season(db, 2025, now=NOW)
    db.commit()
    stat = db.execute(select(NflversePlayerStat).where(NflversePlayerStat.gsis_id == "W1")).scalar_one()
    stat.target_share = 0.25
    db.commit()
    res = mirror.mirror_season(db, 2025, now=LATER)
    assert res.corrected == 1 and res.inserted == 0
    assert [v.version for v in values(db, "target_share", "espn:3001")] == [1, 2]
    assert [v.version for v in values(db, "wopr", "espn:3001")] == [1]


def test_mirror_source_has_no_raw_sql():
    import inspect
    src = inspect.getsource(mirror).lower()
    assert "insert into" not in src and "update analytics" not in src and "delete from" not in src
