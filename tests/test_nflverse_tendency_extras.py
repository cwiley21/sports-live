"""Stand-out selection caps, unclamped scores, copy and FTN coverage."""
import pytest

from src.analytics.nfl import tendency_text as tt, tendencies
from src.models import NflverseTeamGame
from tests.test_nflverse_tendency_page import db, populate, CODES, NOW
from src.nflverse.teams import team_info


def row(key='a', group='pace', side='offense', z=2):
    return dict(key=key, group=group, side=side, status='usable', value=z, league_avg=0,
                delta=z, z=max(-2.5, min(2.5, z)), league_distribution={'sd': 1},
                label='Plays per game', format='per_game')


def test_caps_and_stable_order():
    rs = [row(str(i), z=3) for i in range(5)]
    assert tt.select_stands_out(rs) == ['0', '1']
    rs += [row('def', 'passing', 'defense', 2)]
    assert tt.select_stands_out(rs) == ['0', '1', 'def']


def test_threshold_and_unclamped_order():
    assert tt.select_stands_out([row('low', z=.99), row('edge', z=1)]) == ['edge']
    assert tt.select_stands_out([row('three', z=3), row('four', z=4)]) == ['four', 'three']


def test_missing_and_zero_spread_excluded():
    r = row()
    r['league_distribution']['sd'] = 0
    assert tt.select_stands_out([r]) == []
    r = row()
    r['league_avg'] = None
    assert tt.select_stands_out([r]) == []


def test_t7_variants_and_possessive():
    assert 'sit close' in tt.t7('Bills', [])
    assert 'Most of what' in tt.t7('Bills', [row()])
    rs = [row('a'), row('b'), row('c', 'calling', 'defense')]
    assert "Commanders' biggest" in tt.t7('Commanders', rs, 5)
    assert 'over the last 5 games' in tt.t7('Commanders', rs, 5)
    assert '3 different areas' in tt.t7('Bills', [row(), row('b', 'calling'), row('c', 'passing')])


@pytest.mark.parametrize('fmt,value,gap', [
    ('per_game', '2.1', '2.1'), ('sec1', '2.1 s', '2.1 s'),
    ('share', '210.0%', '210.0 pts'), ('pts', '+2.1 pts', '2.1 pts'),
    ('yd', '2.1 yd', '2.1 yd'), ('decimal1', '2.1', '2.1'),
])
def test_formatters(fmt, value, gap):
    assert tt.format_value_text(2.1, fmt) == value
    assert tt.format_gap_text(2.1, fmt) == gap


def test_t8_no_rows_near_average_and_sides():
    assert tt.t8('Bills', 'offense', 'pace', []) is None
    assert 'Close to' in tt.t8('Bills', 'offense', 'pace', [row(z=.2)])
    off = tt.t8('Bills', 'offense', 'pace', [row()])
    dfn = tt.t8('Bills', 'defense', 'pace', [row(side='defense')])
    assert off.startswith('Bills:') and dfn.startswith('Opponents against Bills:')
    assert not any(word in (off + dfn).lower() for word in ('expected', 'projected', 'should'))


def test_complete_block_and_coverage(db):
    populate(db)
    db.add(NflverseTeamGame(game_id='charting2022', team='BUF', side='off', season=2022,
                           season_type='REG', pa_d=1))
    db.flush()
    block = tendencies.build_block(db, CODES[0], team_info('2'), 2025, 'REG', 'season', 1, NOW)
    assert block['coverage']['first_season'] == 2022 and block['coverage']['last_season'] == 2025
    assert len(block['stands_out']) <= 3
    assert all(k in {r['key'] for r in block['rows']} for k in block['stands_out'])
    assert set(block['takeaways']['t8']) == {'offense', 'defense'}
    assert all(set(groups) == set(tendencies.TENDENCY_GROUPS) for groups in block['takeaways']['t8'].values())
