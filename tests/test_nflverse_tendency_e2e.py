"""Fixture provider through jobs, season swaps, comparisons, legacy fields and mirror."""
from collections import defaultdict
from datetime import timedelta

import pytest
from sqlalchemy import select, func

from src.analytics.nfl import queries as q, team_queries as tq
from src.analytics.nfl.mirror import mirror_season
from src.analytics.nfl.status import dataset_status
from src.models import AnalyticsValue, NflverseAsset, NflversePlay, NflversePlayerStat, NflverseTeamGame, ProviderJob, ProviderHealth
from src.nflverse.jobs import NflverseCheckHandler
from src.nflverse.teams import NFL_TEAM_ESPN_ID
from tests._tendency_ref import _expected, raw, fl
from tests.test_nflverse_tendency_drives import drive_expected
from tests.test_nflverse_tendency_catalog import EXPECTED_MAPPING
from tests.test_nflverse_e2e import world, pipeline, run_jobs, RUN_AT, fixture_plays
from tests.test_nflverse_check import run_check


def independent_sums():
    out = defaultdict(lambda: defaultdict(float))
    drives = drive_expected()
    for (game, team, side), counters in _expected().items():
        totals = out[team, side]
        for key, value in counters.items():
            totals[key] += value
        totals['games'] += 1
        plays = [p for p in fixture_plays() if p['game_id'] == game and
                 p['posteam' if side == 'off' else 'defteam'] == team and
                 p['play_type'] in ('pass', 'run') and p['two_point_attempt'] != '1']
        totals['plays'] += len(plays)
        totals['dropbacks'] += sum(p['qb_dropback'] == '1' for p in plays)
        opposing = plays[0]['posteam']
        for key, value in drives[game, opposing].items():
            totals[key] += value
    return out


def test_all_tendency_values_and_pooled_references_from_raw_csv(world):
    factory, client = world
    pipeline(factory)
    sums = independent_sums()
    checked = set()
    for team in ('DAL', 'PHI', 'SF', 'SEA'):
        response = client.get(f'/analytics/nfl/teams/{NFL_TEAM_ESPN_ID[team]}', params={'season': 2025})
        assert response.status_code == 200
        payload = response.json()
        for row in payload['tendencies']['rows']:
            side, num, den = EXPECTED_MAPPING[row['key']]
            own = sums[team, side]
            assert row['value'] == pytest.approx(own[num] / own[den]), (team, row['key'])
            peers = [r for (t, s), r in sums.items() if s == side and r[den]]
            assert row['league_avg'] == pytest.approx(sum(r[num] for r in peers) / sum(r[den] for r in peers))
            checked.add(row['key'])
    assert checked == set(EXPECTED_MAPPING)


def test_forced_reimport_only_requeues_pbp_and_stats_and_refills(world):
    factory, client = world
    pipeline(factory)
    at = RUN_AT + timedelta(days=1)
    with factory() as db:
        before = {ds: (db.get(NflverseAsset, (ds, '2025')).generation,
                       db.get(NflverseAsset, (ds, '2025')).row_count) for ds in ('pbp', 'stats')}
        for ds in before:
            asset = db.get(NflverseAsset, (ds, '2025'))
            asset.sha256, asset.upstream_seen_at = None, at
        for row in db.scalars(select(NflverseTeamGame).where(NflverseTeamGame.season == 2025)):
            # Represent pre-migration rollups; legacy columns still exist and remain readable.
            for col in ('pass_att', 'rz_trips', 'g4_n', 'pace_n', 'shotgun_n'):
                setattr(row, col, None)
        db.commit()
        assert dataset_status(db, 'pbp', '2025', at) == 'usable'
        assert dataset_status(db, 'pbp', '2025', at + timedelta(hours=49)) == 'stale'
        page = tq.build_team_page(db, NFL_TEAM_ESPN_ID['PHI'], 2025, 'REG', 'season', now=at)
        assert 'team_off_pass_att_pg' not in {r['key'] for r in page['tendencies']['rows']}
        prior_job = db.scalar(select(func.max(ProviderJob.id)))
    run_check(factory, at)
    with factory() as db:
        jobs = db.scalars(select(ProviderJob).where(ProviderJob.id > prior_job,
                          ProviderJob.job_type != NflverseCheckHandler.job_type)).all()
        assert {j.partition_key for j in jobs} == {'pbp:2025', 'stats:2025'}
    run_jobs(factory, at)
    with factory() as db:
        for ds, (generation, count) in before.items():
            asset = db.get(NflverseAsset, (ds, '2025'))
            assert asset.generation > generation and asset.row_count == count and asset.sha256
        assert all(r.pass_att is not None and r.rz_trips is not None and r.pace_n is not None
                   for r in db.scalars(select(NflverseTeamGame).where(NflverseTeamGame.season == 2025)))


def test_legacy_efficiency_and_tiles_remain_unchanged(world):
    factory, client = world
    pipeline(factory)
    body = client.get(f"/analytics/nfl/teams/{NFL_TEAM_ESPN_ID['PHI']}", params={'season': 2025}).json()
    legacy = {r['key']: r for rows in body['rows'].values() for r in rows}
    assert set(legacy) == set(tq.LEGACY_TEAM_KEYS)
    assert set(body['takeaways']) == {'t4', 't5'}
    assert body['tile_keys'] == list(tq.TILE_DEFAULTS)
    for key, side in [('team_off_epa_per_play', 'posteam'), ('team_def_epa_per_play_allowed', 'defteam')]:
        plays = [p for p in fixture_plays() if p[side] == 'PHI' and p['play_type'] in ('pass', 'run')
                 and p['two_point_attempt'] != '1' and p['epa'] not in ('', 'NA')]
        assert legacy[key]['value'] == pytest.approx(sum(float(p['epa']) for p in plays) / len(plays))


def test_mirror_is_idempotent_and_skips_null_counters(world):
    factory, client = world
    pipeline(factory)
    with factory() as db:
        first = mirror_season(db, 2025, now=RUN_AT)
        second = mirror_season(db, 2025, now=RUN_AT)
        assert second.inserted == second.corrected == 0
        assert db.scalar(select(func.count()).select_from(AnalyticsValue).where(
            AnalyticsValue.metric_key == 'team_off_pass_att_pg', AnalyticsValue.period_key == '2025')) == 4
        # A distinct season avoids any pre-existing append-only version for the NULL check.
        db.add(NflverseTeamGame(game_id='old', team='PHI', side='off', season=2024,
                               season_type='REG', plays=60))
        db.flush()
        mirror_season(db, 2024, now=RUN_AT)
        assert db.scalar(select(func.count()).select_from(AnalyticsValue).where(
            AnalyticsValue.period_key == '2024', AnalyticsValue.metric_key == 'team_off_pass_att_pg')) == 0
