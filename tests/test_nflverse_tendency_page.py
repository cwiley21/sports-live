"""Pooled references, missing counters, window gates and additive response schema."""
import math

import pytest
from sqlalchemy import select

from src.analytics.nfl import tendencies, team_queries as tq
from src.api.nfl_schemas import TeamPageResponse
from src.models import NflverseTeamGame
from tests.test_nflverse_team_queries import db, seed, assets, NOW, CODES, ESPN


def populate(db, season=2025):
    seed(db, season=season, games=1, codes=CODES[:3])
    assets(db, season=season)
    db.flush()
    for row in db.execute(select(NflverseTeamGame)).scalars():
        i = CODES.index(row.team)
        row.rz_trips, row.rz_td = ((12, 9) if i == 2 else (4, 1))
        row.g4_go, row.g4_n = i + 1, 5
        row.pass_att, row.shotgun_n = 20 + i * 10, 20 + i * 10
        row.yards = 100 + i * 30
        row.pa_n, row.pa_d = i, 10
    db.flush()


def rows(db, window='season', season=2025):
    return tendencies.build_rows(db, CODES[0], season, 'REG', window, NOW)


def test_pooled_reference_not_mean_of_rates(db):
    populate(db)
    rs, _ = rows(db)
    rz = next(r for r in rs if r['key'] == 'team_off_red_zone_td_rate')
    assert rz['league_avg'] == pytest.approx(11 / 20)
    assert rz['league_avg'] != pytest.approx((.25 + .25 + .75) / 3)


def test_z_and_delta_have_same_sign(db):
    populate(db)
    for r in rows(db)[0]:
        if r['z'] is not None and r['z'] != 0:
            assert math.copysign(1, r['z']) == math.copysign(1, r['delta'])
            if abs(r['z']) < 2.5:
                assert r['z'] * r['league_distribution']['sd'] == pytest.approx(r['delta'])


def test_lower_better_and_descriptive_ranks(db):
    populate(db)
    rs = {r['key']: r for r in rows(db)[0]}
    assert rs['team_def_yards_per_play_allowed']['rank'] == 1
    assert rs['team_off_pass_att_pg']['rank'] == 3
    assert rs['team_off_pass_att_pg']['rank_order'] == 'highest_first'


def test_l5_gates_but_l10_keeps_situational_metrics(db):
    populate(db)
    five, note = rows(db, 'l5')
    ten, _ = rows(db, 'l10')
    assert note
    assert not any('red_zone' in r['key'] or 'fourth_down' in r['key'] for r in five)
    assert any('red_zone' in r['key'] for r in ten)


def test_null_counter_not_present_and_legacy_plays_available(db):
    seed(db, games=1, codes=CODES[:2])
    assets(db)
    db.flush()
    keys = {r['key'] for r in rows(db)[0]}
    assert 'team_off_plays_pg' in keys
    assert not keys & {'team_off_shotgun_rate', 'team_off_pace', 'team_off_red_zone_td_rate'}


def test_ftn_before_2022_is_hidden(db):
    populate(db, season=2021)
    assert not any(r['source'] == 'ftn' for r in rows(db, season=2021)[0])


def test_page_preserves_legacy_groups_and_schema(db):
    populate(db)
    p = tq.build_team_page(db, ESPN[CODES[0]], 2025, 'REG', 'l5', now=NOW)
    assert set(p['rows']) == {'offense', 'defense', 'charting'}
    assert set(p['takeaways']) == {'t4', 't5'}
    assert {r['key'] for rs in p['rows'].values() for r in rs} <= set(tq.LEGACY_TEAM_KEYS)
    assert p['season_only_note'] is False and p['tendencies']['season_only_note'] is True
    p['roster'] = []
    assert TeamPageResponse.model_validate(p).tendencies.rows


def test_only_two_pooled_queries(db, monkeypatch):
    populate(db)
    original, calls = tendencies.pooled_team, []
    def counted(*args):
        calls.append(args[3])
        return original(*args)
    monkeypatch.setattr(tendencies, 'pooled_team', counted)
    rows(db)
    assert calls == ['off', 'def']
