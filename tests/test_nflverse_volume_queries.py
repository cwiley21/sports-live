"""Weekly volume arithmetic, position cohorts, missing-column semantics and mirror parity."""
from collections import defaultdict

import pytest
from sqlalchemy import select

from src.analytics.nfl import queries as q
from src.analytics.nfl.mirror import mirror_season
from src.models import AnalyticsValue, NflversePlayerStat, ProviderIdLink
from tests.test_nflverse_cohorts import db, player
from tests.test_nflverse_rollup import db as excerpt_db
from tests._tendency_ref import raw, fl


@pytest.fixture(autouse=True)
def clean_cohorts():
    q.clear_cohort_cache()
    yield
    q.clear_cohort_cache()


def weekly(db, gsis, attempts, *, st="REG", **fields):
    for week, value in enumerate(attempts, 1):
        db.add(NflversePlayerStat(season=2025, season_type=st, week=week,
                                  gsis_id=gsis, attempts=value,
                                  **{k: v[week - 1] if isinstance(v, list) else v for k, v in fields.items()}))
    db.flush()
    q.clear_cohort_cache()


def cohort(db, key="vol_qb_pass_att_pg", window="season", st="REG", group="QB"):
    return q.cohort_for(db, key, 2025, st, window, group)


def test_zero_game_in_denominator(db):
    player(db, "Q", "QB")
    weekly(db, "Q", [30, 0, 40])
    c = cohort(db)
    assert c.all_values["Q"] == pytest.approx(70 / 3)
    assert c.extra["games"]["Q"] == 3 and c.ns["Q"] == 70


@pytest.mark.parametrize("window,expected", [("l5", 10), ("l10", 7.5), ("season", 6.5)])
def test_last_n_weekly_rows(db, window, expected):
    player(db, "Q", "QB")
    weekly(db, "Q", list(range(1, 13)))
    db.add(NflversePlayerStat(season=2025, season_type="REG", week=0, gsis_id="Q", attempts=99999))
    db.flush()
    assert cohort(db, window=window).all_values["Q"] == expected


def test_opportunity_floor_not_game_floor(db):
    player(db, "Q", "QB")
    weekly(db, "Q", [33, 33, 33])
    assert "Q" in cohort(db).all_values and "Q" not in cohort(db).values
    assert "Q" in cohort(db, window="l10").values


def test_pooled_position_mean(db):
    player(db, "A", "QB")
    player(db, "B", "QB")
    weekly(db, "A", [100], passing_yards=[1000])
    weekly(db, "B", [50, 50], passing_yards=[100, 100])
    c = cohort(db, "vol_qb_pass_yds_pg")
    assert c.mean == 400
    assert c.mean != sum(c.values.values()) / 2


def test_post_and_both_isolation(db):
    player(db, "Q", "QB")
    weekly(db, "Q", [100])
    weekly(db, "Q", [20, 30], st="POST")
    assert cohort(db).all_values["Q"] == 100
    assert cohort(db, st="POST").all_values["Q"] == 25
    assert cohort(db, st="BOTH").all_values == {}


def test_rec_combines_wr_te_and_fb_maps_to_rb(db):
    for gsis, pos in (("W", "WR"), ("T", "TE"), ("F", "FB")):
        player(db, gsis, pos)
        weekly(db, gsis, [0], targets=50, carries=60, receiving_yards=100)
    assert set(cohort(db, "vol_rec_targets_pg", group="REC").values) == {"W", "T"}
    assert set(cohort(db, "vol_rb_carries_pg", group="RB").values) == {"F"}


def test_missing_new_column_is_not_zero(db):
    player(db, "Q", "QB")
    weekly(db, "Q", [30, 40])
    assert "Q" not in cohort(db, "vol_qb_pass_yds_pg").all_values
    assert cohort(db).all_values["Q"] == 35


@pytest.mark.parametrize("key,stat,group", [
    ("vol_qb_pass_yds_pg", "passing_yards", "QB"),
    ("vol_rb_rush_yds_pg", "rushing_yards", "RB"),
    ("vol_rec_rec_yds_pg", "receiving_yards", "REC"),
])
def test_excerpt_against_csv(excerpt_db, key, stat, group):
    expected = defaultdict(list)
    for r in raw("stats_player_week_2025_excerpt.csv"):
        if q.catalog_group(r.get("position_group"), r["position"]) == group:
            expected[r["player_id"]].append(fl(r[stat]))
    c = cohort(excerpt_db, key, group=group)
    assert expected and c.all_values
    for gsis, values in expected.items():
        present = [v for v in values if v is not None]
        if present:
            assert c.all_values[gsis] == pytest.approx(sum(present) / len(values))


def test_mirror_writes_volume_and_omits_null_yards(db):
    from tests._registries import snapshot_registries, restore_registries
    from src.analytics import registry
    saved = snapshot_registries()
    try:
        registry.ensure_loaded()
        for gsis in ("Q", "NULL"):
            player(db, gsis, "QB")
            db.add(ProviderIdLink(provider="nflverse", sport="nfl", entity_type="player",
                provider_key=gsis, internal_key="espn:" + gsis, status="auto", match_rule="crosswalk_id"))
        weekly(db, "Q", [50, 50], passing_yards=[200, 300])
        weekly(db, "NULL", [50, 50])
        mirror_season(db, 2025, now=__import__('datetime').datetime(2026, 1, 10))
        vals = db.execute(select(AnalyticsValue).where(AnalyticsValue.metric_key == "vol_qb_pass_yds_pg")).scalars().all()
        assert [(v.entity_key, v.value_num) for v in vals] == [("espn:Q", 250)]
    finally:
        restore_registries(saved)
