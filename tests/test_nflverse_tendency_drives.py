"""Drive aggregates checked independently against raw CSV and literal synthetic clocks."""
from collections import defaultdict

import pytest
from sqlalchemy import select

from src.models import NflverseGame, NflversePlay, NflverseTeamGame
from src.nflverse import rollup
from tests._tendency_ref import raw, fl, it
from tests.test_nflverse_rollup import db

COUNTERS = ('rz_trips', 'rz_td', 'g4_go', 'g4_n', 'pace_sec', 'pace_n', 'npace_sec', 'npace_n')


def drive_expected():
    games = {r['game_id'] for r in raw('games_excerpt.csv') if fl(r['home_score']) is not None}
    drives = defaultdict(list)
    expected = defaultdict(lambda: dict.fromkeys(COUNTERS, 0))
    for p in raw('pbp_2025_excerpt.csv.gz'):
        if p['game_id'] not in games or p['posteam'] in ('', 'NA'):
            continue
        k = p['game_id'], p['posteam']
        if it(p['down']) == 4 and p['play_type'] in ('pass', 'run', 'punt', 'field_goal') and not it(p['two_point_attempt']):
            expected[k]['g4_n'] += 1
            expected[k]['g4_go'] += p['play_type'] in ('pass', 'run')
        if p['fixed_drive'] not in ('', 'NA') and p['play_type'] not in ('', 'NA'):
            drives[k + (p['fixed_drive'],)].append(p)
    for (game, team, _), plays in drives.items():
        e = expected[game, team]
        plays.sort(key=lambda p: float(p['play_id']))
        valid = [p for p in plays if p['play_type'] in ('pass', 'run') and not it(p['two_point_attempt'])]
        trip = any(fl(p['yardline_100']) is not None and fl(p['yardline_100']) <= 20 for p in valid)
        e['rz_trips'] += trip
        e['rz_td'] += trip and max((p['fixed_drive_result'] for p in valid), default='') == 'Touchdown'
        for p, nxt in zip(plays, plays[1:]):
            if p not in valid or fl(p['game_seconds_remaining']) is None or fl(nxt['game_seconds_remaining']) is None:
                continue
            gap = fl(p['game_seconds_remaining']) - fl(nxt['game_seconds_remaining'])
            e['pace_n'] += 1
            e['pace_sec'] += gap
            wp, hs, qtr = fl(p['wp']), fl(p['half_seconds_remaining']), it(p['qtr'])
            if it(p['down']) in (1, 2) and wp is not None and .2 <= wp <= .8 and hs is not None and hs > 120 and qtr is not None and qtr <= 4:
                e['npace_n'] += 1
                e['npace_sec'] += gap
    return expected


def test_excerpt_independent_recompute(db):
    expected = drive_expected()
    rollup.rebuild_season(db, 2025)
    for row in db.execute(select(NflverseTeamGame)).scalars():
        key = row.game_id, row.team if row.side == 'off' else row.opp
        for col in COUNTERS:
            assert getattr(row, col) == pytest.approx(expected[key][col]), (key, col)


def synthetic(db, result='Touchdown', neutral=False):
    db.add(NflverseGame(game_id='synthetic', season=2099, season_type='REG', week=1,
                       home_team='KC', away_team='BUF', home_score=7, away_score=0))
    for i, (clock, kind) in enumerate(zip((3000, 2970, 2940, 2900, 2860, 2860), ('pass', 'run', 'pass', 'run', 'punt', None)), 1):
        db.add(NflversePlay(game_id='synthetic', play_id=i, season=2099, season_type='REG',
            week=1, posteam='KC', defteam='BUF', fixed_drive=1, fixed_drive_result=result,
            game_seconds_remaining=clock, play_type=kind, down=4 if i == 5 else 1,
            yardline_100=10 if i == 3 else 50, qtr=2,
            half_seconds_remaining=500, wp=.5 if not neutral or i in (2, 3) else .9))
    db.flush()
    rollup.rebuild_season(db, 2099)
    return db.execute(select(NflverseTeamGame).where(NflverseTeamGame.season == 2099)).scalars().all()


def test_synthetic_clock_gaps(db):
    # 30 + 30 + 40 + 40 = 140; punt and NULL marker add no starting snap.
    for row in synthetic(db):
        assert (row.pace_n, row.pace_sec) == (4, 140)


def test_neutral_starting_play_only(db):
    for row in synthetic(db, neutral=True):
        assert (row.npace_n, row.npace_sec) == (2, 70)


def test_red_zone_touchdown_and_defense_parity(db):
    rows = synthetic(db)
    assert {r.side for r in rows} == {'off', 'def'}
    assert all((r.rz_trips, r.rz_td) == (1, 1) for r in rows)
    assert [getattr(rows[0], c) for c in COUNTERS] == [getattr(rows[1], c) for c in COUNTERS]


def test_pick_six_is_not_offensive_touchdown(db):
    assert all(r.rz_td == 0 and r.rz_trips == 1 for r in synthetic(db, result='Opp touchdown'))


def test_fourth_down_punt_and_no_null_counters(db):
    for row in synthetic(db):
        assert (row.g4_go, row.g4_n) == (0, 1)
        assert all(getattr(row, c) is not None for c in COUNTERS)
