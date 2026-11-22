"""Volume copy boundaries and additive player payload behavior with legacy takeaways intact."""
import pytest

from src.analytics.nfl import queries as q, takeaways
from src.models import NflversePlayerStat, ProviderIdLink
from tests.test_nflverse_player_queries import db, adv, league, rows, person, games, NOW
from tests.test_nflverse_volume_queries import weekly

ROW_FIELDS = {'key', 'label', 'group', 'value', 'unit', 'format', 'n', 'n_unit', 'direction',
              'periods', 'peer_avg', 'league_avg', 'peer_avg_pct', 'league_avg_pct', 'percentile',
              'cohort_size', 'cohort_floor', 'cohort_unit', 'below_floor', 'definition',
              'cohort_text', 'source_text', 'status', 'source_as_of'}


@pytest.mark.parametrize('p,fragment', [(90, 'top 10%'), (89, 'above'), (60, 'above'),
    (59, 'Near'), (40, 'Near'), (39, 'below'), (11, 'below'), (10, 'bottom 10%')])
def test_t9_directional_boundaries(p, fragment):
    text = takeaways.t9('Passing yards per game', '200.0', p, 'QBs', descriptive=False)
    assert fragment in text
    assert not any(w in text.lower() for w in ('expected', 'projected', 'should'))


@pytest.mark.parametrize('p,fragment', [(60, 'more than 60%'), (59, 'Near'), (40, 'fewer than 60%'),
                                       (41, 'Near'), (39, 'fewer than 61%')])
def test_t9_descriptive_boundaries_and_window(p, fragment):
    text = takeaways.t9('Targets per game', '9.1', p, 'receivers', descriptive=True, window_k=5)
    assert fragment in text and text.endswith('over the last 5 games.')


def add_weeklies(db):
    for i in range(6):
        weekly(db, f'Q{i}', [20] * 8, passing_yards=150 + 30 * i, passing_tds=i / 2)
    weekly(db, 'QLOW', [10] * 3, passing_yards=90, passing_tds=1)
    weekly(db, 'R0', [0] * 6, carries=15, rushing_yards=60, targets=4)
    for i in range(3):
        weekly(db, f'W{i}', [0] * 6, targets=10, receptions=6, receiving_yards=50 + 10 * i,
               receiving_air_yards=80)
    db.commit()
    q.clear_cohort_cache()


@pytest.mark.parametrize('subject,count', [('Q3', 3), ('R0', 3), ('W1', 4)])
def test_volume_group_counts_order_and_fields(db, subject, count):
    league(db)
    add_weeklies(db)
    payload = adv(db, subject)
    groups = payload['groups']
    assert [g['key'] for g in groups][:2] == ['efficiency', 'volume']
    volume = next(g for g in groups if g['key'] == 'volume')
    assert volume['label'] == 'Volume (per game)' and len(volume['rows']) == count
    for row in volume['rows']:
        assert set(row) == ROW_FIELDS
        assert row['source_text'] == 'Source: NFL weekly player stats via nflverse.'


def test_legacy_takeaways_invariant(db):
    league(db)
    before = adv(db, 'Q3', window='l5')['takeaways']
    add_weeklies(db)
    after = adv(db, 'Q3', window='l5')['takeaways']
    assert before == after and set(after) == {'t1', 't3'}


def test_no_weeklies_keeps_phase12_groups(db):
    league(db)
    payload = adv(db, 'Q3')
    assert [g['key'] for g in payload['groups']][:2] == ['efficiency', 'passing']
    assert payload['volume_takeaway'] is None


def test_below_floor_keeps_value_reference_but_no_percentile(db):
    league(db)
    add_weeklies(db)
    row = rows(adv(db, 'QLOW'))['vol_qb_pass_yds_pg']
    assert row['value'] == 90 and row['n'] == 30 and row['peer_avg'] is not None
    assert row['percentile'] is None and row['cohort_text'] == 'Below 100 attempts for a percentile'


def test_peerless_volume_copy(db):
    league(db)
    add_weeklies(db)
    row = rows(adv(db, 'R0'))['vol_rb_carries_pg']
    assert row['percentile'] is None
    assert row['cohort_text'] == 'No other running backs meet 50+ carries yet.'


def test_t9_uses_directional_row_and_both_hides_volume(db):
    league(db)
    add_weeklies(db)
    assert adv(db, 'Q3')['volume_takeaway'].startswith(('Passing yards per game', 'Passing TDs per game', 'Near'))
    assert not adv(db, 'Q3')['volume_takeaway'].startswith('Pass attempts per game')
    both = adv(db, 'Q3', st='BOTH')
    assert all(g['key'] != 'volume' for g in both['groups']) and both['volume_takeaway'] is None


def test_post_and_l5_volume_payload(db):
    league(db)
    add_weeklies(db)
    weekly(db, 'Q3', [40, 20], st='POST', passing_yards=[400, 200], passing_tds=2)
    db.commit()
    assert rows(adv(db, 'Q3', st='POST'))['vol_qb_pass_yds_pg']['value'] == 300
    assert rows(adv(db, 'Q3', window='l5'))['vol_qb_pass_att_pg']['n'] == 100


def test_volume_api_additive_contract(monkeypatch):
    from src.api import nfl_players
    from tests._nfl_api_helpers import make_env
    db, client, _ = make_env(monkeypatch, nfl_players.router, clock_modules=(nfl_players,))
    try:
        league(db)
        add_weeklies(db)
        db.add(ProviderIdLink(provider='nflverse', sport='nfl', entity_type='player', provider_key='Q3',
                             internal_key='espn:5003', status='auto', match_rule='crosswalk_id'))
        db.commit()
        response = client.get('/analytics/nfl/players/5003/advanced?season=2025')
        assert response.status_code == 200
        body = response.json()
        previous_keys = {'espn_id', 'player', 'seasons', 'season', 'season_type', 'window', 'windows',
                         'games_completed', 'groups', 'tile_keys', 'pinned_keys', 'form', 'takeaways',
                         'season_only_note', 'has_usable_group', 'attribution'}
        assert set(body) == previous_keys | {'volume_takeaway'}
        assert set(body['takeaways']) == {'t1', 't3'} and body['volume_takeaway']
        assert next(g for g in body['groups'] if g['id'] == 'volume')['title'] == 'Volume (per game)'
    finally:
        db.close()
