"""Frozen baseline: never edit after application; add a new revision instead.

Revision ID: 0001_baseline
Revises: 
Create Date: 2026-11-16 13:46:17.236002
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "0001_baseline"
down_revision = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Integer primary keys retain SQLAlchemy's default autoincrement behavior:
    # PostgreSQL creates SERIAL sequences discoverable by pg_get_serial_sequence.
    op.create_table('analytics_values',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('metric_key', sa.String(length=80), nullable=True),
    sa.Column('calc_version', sa.Integer(), nullable=True),
    sa.Column('source_key', sa.String(length=40), nullable=True),
    sa.Column('sport', sa.String(length=10), nullable=True),
    sa.Column('entity_type', sa.String(length=12), nullable=True),
    sa.Column('entity_key', sa.String(), nullable=True),
    sa.Column('scope', sa.String(length=10), nullable=True),
    sa.Column('period_key', sa.String(length=40), nullable=True),
    sa.Column('version', sa.Integer(), nullable=True),
    sa.Column('value_num', sa.Float(), nullable=True),
    sa.Column('value_text', sa.Text(), nullable=True),
    sa.Column('value_json', sa.Text(), nullable=True),
    sa.Column('sample_size', sa.Integer(), nullable=True),
    sa.Column('content_hash', sa.String(length=64), nullable=True),
    sa.Column('source_as_of', sa.DateTime(), nullable=True),
    sa.Column('fetched_at', sa.DateTime(), nullable=False),
    sa.Column('available_at', sa.DateTime(), nullable=False),
    sa.Column('job_id', sa.Integer(), nullable=True),
    sa.Column('source_ref', sa.String(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_analytics_values')),
    sa.UniqueConstraint('metric_key', 'calc_version', 'source_key', 'sport', 'entity_type', 'entity_key', 'scope', 'period_key', 'version', name='uq_analytics_value_version')
    )
    op.create_index('ix_analytics_lookup', 'analytics_values', ['sport', 'entity_type', 'entity_key', 'metric_key'], unique=False)
    op.create_table('canonical_entities',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('entity_type', sa.String(length=10), nullable=True),
    sa.Column('sport', sa.String(length=10), nullable=True),
    sa.Column('display_name', sa.String(), nullable=True),
    sa.Column('created_by_link_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_canonical_entities'))
    )
    op.create_table('game_cache',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('game_data', sa.String(), nullable=False),
    sa.Column('cached_at', sa.DateTime(), nullable=True),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_game_cache'))
    )
    op.create_index(op.f('ix_game_cache_game_id'), 'game_cache', ['game_id'], unique=True)
    op.create_table('game_odds',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('home_ml_odds', sa.Integer(), nullable=True),
    sa.Column('away_ml_odds', sa.Integer(), nullable=True),
    sa.Column('home_ml_prob', sa.Float(), nullable=True),
    sa.Column('away_ml_prob', sa.Float(), nullable=True),
    sa.Column('spread', sa.Float(), nullable=True),
    sa.Column('spread_odds', sa.Integer(), nullable=True),
    sa.Column('spread_away_odds', sa.Integer(), nullable=True),
    sa.Column('total', sa.Float(), nullable=True),
    sa.Column('over_odds', sa.Integer(), nullable=True),
    sa.Column('under_odds', sa.Integer(), nullable=True),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('fetched_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_game_odds'))
    )
    op.create_index(op.f('ix_game_odds_game_id'), 'game_odds', ['game_id'], unique=False)
    op.create_index(op.f('ix_game_odds_sport'), 'game_odds', ['sport'], unique=False)
    op.create_index('uq_game_odds_game_sport', 'game_odds', ['game_id', 'sport'], unique=True)
    op.create_table('game_odds_history',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('home_ml_odds', sa.Integer(), nullable=True),
    sa.Column('away_ml_odds', sa.Integer(), nullable=True),
    sa.Column('spread', sa.Float(), nullable=True),
    sa.Column('spread_odds', sa.Integer(), nullable=True),
    sa.Column('spread_away_odds', sa.Integer(), nullable=True),
    sa.Column('total', sa.Float(), nullable=True),
    sa.Column('over_odds', sa.Integer(), nullable=True),
    sa.Column('under_odds', sa.Integer(), nullable=True),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('content_hash', sa.String(length=40), nullable=False),
    sa.Column('fetched_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_game_odds_history'))
    )
    op.create_index('ix_game_odds_history_key', 'game_odds_history', ['game_id', 'sport', 'fetched_at'], unique=False)
    op.create_table('games',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('espn_id', sa.String(), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('season', sa.Integer(), nullable=True),
    sa.Column('season_type', sa.Integer(), nullable=True),
    sa.Column('week', sa.Integer(), nullable=True),
    sa.Column('game_date', sa.DateTime(), nullable=True),
    sa.Column('home_team_id', sa.String(), nullable=True),
    sa.Column('home_team_abbr', sa.String(), nullable=True),
    sa.Column('away_team_id', sa.String(), nullable=True),
    sa.Column('away_team_abbr', sa.String(), nullable=True),
    sa.Column('home_score', sa.Integer(), nullable=True),
    sa.Column('away_score', sa.Integer(), nullable=True),
    sa.Column('state', sa.String(), nullable=True),
    sa.Column('completed', sa.Boolean(), nullable=True),
    sa.Column('venue', sa.String(), nullable=True),
    sa.Column('box_ingested_at', sa.DateTime(), nullable=True),
    sa.Column('was_suspended', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_games')),
    sa.UniqueConstraint('espn_id', name=op.f('uq_games_espn_id'))
    )
    op.create_index('ix_games_box_ingested_at', 'games', ['box_ingested_at'], unique=False)
    op.create_index('ix_games_sport_season_type', 'games', ['sport', 'season', 'season_type'], unique=False)
    op.create_table('llm_advice_cache',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('prediction_type', sa.String(length=50), nullable=False),
    sa.Column('pick', sa.String(length=50), nullable=False),
    sa.Column('advice', sa.String(length=2000), nullable=False),
    sa.Column('payload_json', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_llm_advice_cache'))
    )
    op.create_index(op.f('ix_llm_advice_cache_game_id'), 'llm_advice_cache', ['game_id'], unique=False)
    op.create_table('nflverse_assets',
    sa.Column('dataset', sa.String(length=40), nullable=False),
    sa.Column('partition', sa.String(length=20), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('size', sa.Integer(), nullable=True),
    sa.Column('release_updated_at', sa.DateTime(), nullable=True),
    sa.Column('fetched_at', sa.DateTime(), nullable=True),
    sa.Column('activated_at', sa.DateTime(), nullable=True),
    sa.Column('row_count', sa.Integer(), nullable=True),
    sa.Column('header_hash', sa.String(length=64), nullable=True),
    sa.Column('state', sa.String(length=8), nullable=False),
    sa.Column('upstream_sha256', sa.String(length=64), nullable=True),
    sa.Column('upstream_seen_at', sa.DateTime(), nullable=True),
    sa.Column('generation', sa.Integer(), nullable=False),
    sa.Column('report_json', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('dataset', 'partition', name=op.f('pk_nflverse_assets'))
    )
    op.create_table('nflverse_ftn_plays',
    sa.Column('game_id', sa.String(length=20), nullable=False),
    sa.Column('play_id', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('season', sa.Integer(), nullable=False),
    sa.Column('week', sa.Integer(), nullable=True),
    sa.Column('n_blitzers', sa.Integer(), nullable=True),
    sa.Column('n_pass_rushers', sa.Integer(), nullable=True),
    sa.Column('is_play_action', sa.Integer(), nullable=True),
    sa.Column('is_screen_pass', sa.Integer(), nullable=True),
    sa.Column('is_rpo', sa.Integer(), nullable=True),
    sa.Column('is_no_huddle', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('game_id', 'play_id', name=op.f('pk_nflverse_ftn_plays'))
    )
    op.create_table('nflverse_games',
    sa.Column('game_id', sa.String(length=20), nullable=False),
    sa.Column('season', sa.Integer(), nullable=False),
    sa.Column('season_type', sa.String(length=4), nullable=False),
    sa.Column('week', sa.Integer(), nullable=True),
    sa.Column('gameday', sa.DateTime(), nullable=True),
    sa.Column('home_team', sa.String(length=4), nullable=True),
    sa.Column('away_team', sa.String(length=4), nullable=True),
    sa.Column('home_score', sa.Integer(), nullable=True),
    sa.Column('away_score', sa.Integer(), nullable=True),
    sa.Column('espn', sa.String(length=20), nullable=True),
    sa.PrimaryKeyConstraint('game_id', name=op.f('pk_nflverse_games'))
    )
    op.create_index(op.f('ix_nflverse_games_espn'), 'nflverse_games', ['espn'], unique=False)
    op.create_table('nflverse_ngs',
    sa.Column('family', sa.String(length=10), nullable=False),
    sa.Column('season', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('season_type', sa.String(length=4), nullable=False),
    sa.Column('week', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('gsis_id', sa.String(length=20), nullable=False),
    sa.Column('position', sa.String(length=6), nullable=True),
    sa.Column('team', sa.String(length=4), nullable=True),
    sa.Column('attempts', sa.Float(), nullable=True),
    sa.Column('avg_time_to_throw', sa.Float(), nullable=True),
    sa.Column('targets', sa.Float(), nullable=True),
    sa.Column('receptions', sa.Float(), nullable=True),
    sa.Column('avg_separation', sa.Float(), nullable=True),
    sa.Column('avg_yac_above_expectation', sa.Float(), nullable=True),
    sa.Column('rush_attempts', sa.Float(), nullable=True),
    sa.Column('rush_yards_over_expected_per_att', sa.Float(), nullable=True),
    sa.PrimaryKeyConstraint('family', 'season', 'season_type', 'week', 'gsis_id', name=op.f('pk_nflverse_ngs'))
    )
    op.create_table('nflverse_player_game',
    sa.Column('season', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('season_type', sa.String(length=4), nullable=False),
    sa.Column('game_id', sa.String(length=20), nullable=False),
    sa.Column('gsis_id', sa.String(length=20), nullable=False),
    sa.Column('role', sa.String(length=12), nullable=False),
    sa.Column('week', sa.Integer(), nullable=True),
    sa.Column('game_date', sa.DateTime(), nullable=True),
    sa.Column('team', sa.String(length=4), nullable=True),
    sa.Column('opp', sa.String(length=4), nullable=True),
    sa.Column('n', sa.Integer(), nullable=True),
    sa.Column('sum_epa', sa.Float(), nullable=True),
    sa.Column('n_epa', sa.Integer(), nullable=True),
    sa.Column('sum_succ', sa.Float(), nullable=True),
    sa.Column('n_succ', sa.Integer(), nullable=True),
    sa.Column('sum_cpoe', sa.Float(), nullable=True),
    sa.Column('n_cpoe', sa.Integer(), nullable=True),
    sa.Column('sum_air', sa.Float(), nullable=True),
    sa.Column('n_air', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('season', 'season_type', 'game_id', 'gsis_id', 'role', name=op.f('pk_nflverse_player_game'))
    )
    op.create_index('ix_nflverse_pg_window', 'nflverse_player_game', ['season', 'season_type', 'role', 'gsis_id', 'game_date'], unique=False)
    op.create_table('nflverse_player_stats',
    sa.Column('season', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('season_type', sa.String(length=4), nullable=False),
    sa.Column('week', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('gsis_id', sa.String(length=20), nullable=False),
    sa.Column('team', sa.String(length=4), nullable=True),
    sa.Column('position', sa.String(length=6), nullable=True),
    sa.Column('targets', sa.Float(), nullable=True),
    sa.Column('receptions', sa.Float(), nullable=True),
    sa.Column('receiving_air_yards', sa.Float(), nullable=True),
    sa.Column('target_share', sa.Float(), nullable=True),
    sa.Column('air_yards_share', sa.Float(), nullable=True),
    sa.Column('wopr', sa.Float(), nullable=True),
    sa.Column('passing_epa', sa.Float(), nullable=True),
    sa.Column('passing_cpoe', sa.Float(), nullable=True),
    sa.Column('rushing_epa', sa.Float(), nullable=True),
    sa.Column('receiving_epa', sa.Float(), nullable=True),
    sa.Column('attempts', sa.Float(), nullable=True),
    sa.Column('carries', sa.Float(), nullable=True),
    sa.Column('passing_yards', sa.Float(), nullable=True),
    sa.Column('passing_tds', sa.Float(), nullable=True),
    sa.Column('rushing_yards', sa.Float(), nullable=True),
    sa.Column('receiving_yards', sa.Float(), nullable=True),
    sa.PrimaryKeyConstraint('season', 'season_type', 'week', 'gsis_id', name=op.f('pk_nflverse_player_stats'))
    )
    op.create_table('nflverse_players',
    sa.Column('gsis_id', sa.String(length=20), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=True),
    sa.Column('position', sa.String(length=6), nullable=True),
    sa.Column('position_group', sa.String(length=6), nullable=True),
    sa.Column('latest_team', sa.String(length=4), nullable=True),
    sa.Column('espn_id', sa.String(length=20), nullable=True),
    sa.Column('birth_date', sa.String(length=12), nullable=True),
    sa.Column('last_season', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('gsis_id', name=op.f('pk_nflverse_players'))
    )
    op.create_index(op.f('ix_nflverse_players_espn_id'), 'nflverse_players', ['espn_id'], unique=False)
    op.create_table('nflverse_plays',
    sa.Column('game_id', sa.String(length=20), nullable=False),
    sa.Column('play_id', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('season', sa.Integer(), nullable=False),
    sa.Column('season_type', sa.String(length=4), nullable=False),
    sa.Column('week', sa.Integer(), nullable=True),
    sa.Column('game_date', sa.DateTime(), nullable=True),
    sa.Column('home_team', sa.String(length=4), nullable=True),
    sa.Column('away_team', sa.String(length=4), nullable=True),
    sa.Column('posteam', sa.String(length=4), nullable=True),
    sa.Column('defteam', sa.String(length=4), nullable=True),
    sa.Column('play_type', sa.String(length=20), nullable=True),
    sa.Column('qtr', sa.Integer(), nullable=True),
    sa.Column('down', sa.Integer(), nullable=True),
    sa.Column('ydstogo', sa.Integer(), nullable=True),
    sa.Column('yardline_100', sa.Float(), nullable=True),
    sa.Column('game_seconds_remaining', sa.Float(), nullable=True),
    sa.Column('score_differential', sa.Float(), nullable=True),
    sa.Column('epa', sa.Float(), nullable=True),
    sa.Column('qb_epa', sa.Float(), nullable=True),
    sa.Column('success', sa.Integer(), nullable=True),
    sa.Column('cpoe', sa.Float(), nullable=True),
    sa.Column('air_yards', sa.Float(), nullable=True),
    sa.Column('yards_gained', sa.Float(), nullable=True),
    sa.Column('xpass', sa.Float(), nullable=True),
    sa.Column('pass_oe', sa.Float(), nullable=True),
    sa.Column('wpa', sa.Float(), nullable=True),
    sa.Column('wp', sa.Float(), nullable=True),
    sa.Column('pass_attempt', sa.Integer(), nullable=True),
    sa.Column('rush_attempt', sa.Integer(), nullable=True),
    sa.Column('sack', sa.Integer(), nullable=True),
    sa.Column('qb_dropback', sa.Integer(), nullable=True),
    sa.Column('qb_scramble', sa.Integer(), nullable=True),
    sa.Column('qb_spike', sa.Integer(), nullable=True),
    sa.Column('qb_kneel', sa.Integer(), nullable=True),
    sa.Column('two_point_attempt', sa.Integer(), nullable=True),
    sa.Column('complete_pass', sa.Integer(), nullable=True),
    sa.Column('touchdown', sa.Integer(), nullable=True),
    sa.Column('interception', sa.Integer(), nullable=True),
    sa.Column('fumble_lost', sa.Integer(), nullable=True),
    sa.Column('passer_player_id', sa.String(length=20), nullable=True),
    sa.Column('rusher_player_id', sa.String(length=20), nullable=True),
    sa.Column('receiver_player_id', sa.String(length=20), nullable=True),
    sa.Column('id', sa.String(length=30), nullable=True),
    sa.Column('passer_player_name', sa.String(length=60), nullable=True),
    sa.Column('rusher_player_name', sa.String(length=60), nullable=True),
    sa.Column('receiver_player_name', sa.String(length=60), nullable=True),
    sa.Column('shotgun', sa.Integer(), nullable=True),
    sa.Column('no_huddle', sa.Integer(), nullable=True),
    sa.Column('fixed_drive', sa.Integer(), nullable=True),
    sa.Column('fixed_drive_result', sa.String(length=30), nullable=True),
    sa.Column('half_seconds_remaining', sa.Float(), nullable=True),
    sa.Column('third_down_converted', sa.Integer(), nullable=True),
    sa.Column('third_down_failed', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('game_id', 'play_id', name=op.f('pk_nflverse_plays'))
    )
    op.create_index('ix_nflverse_plays_defteam', 'nflverse_plays', ['season', 'defteam'], unique=False)
    op.create_index('ix_nflverse_plays_posteam', 'nflverse_plays', ['season', 'posteam'], unique=False)
    op.create_index('ix_nflverse_plays_season_type', 'nflverse_plays', ['season', 'season_type', 'week'], unique=False)
    op.create_table('nflverse_stage',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('dataset', sa.String(length=40), nullable=False),
    sa.Column('partition', sa.String(length=20), nullable=False),
    sa.Column('generation', sa.Integer(), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('row_json', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_nflverse_stage'))
    )
    op.create_index('ix_nflverse_stage_unit', 'nflverse_stage', ['dataset', 'partition', 'generation', 'seq'], unique=False)
    op.create_table('nflverse_team_game',
    sa.Column('game_id', sa.String(length=20), nullable=False),
    sa.Column('team', sa.String(length=4), nullable=False),
    sa.Column('side', sa.String(length=3), nullable=False),
    sa.Column('season', sa.Integer(), nullable=False),
    sa.Column('season_type', sa.String(length=4), nullable=False),
    sa.Column('week', sa.Integer(), nullable=True),
    sa.Column('game_date', sa.DateTime(), nullable=True),
    sa.Column('opp', sa.String(length=4), nullable=True),
    sa.Column('plays', sa.Integer(), nullable=True),
    sa.Column('sum_epa', sa.Float(), nullable=True),
    sa.Column('n_epa', sa.Integer(), nullable=True),
    sa.Column('sum_succ', sa.Float(), nullable=True),
    sa.Column('n_succ', sa.Integer(), nullable=True),
    sa.Column('dropbacks', sa.Integer(), nullable=True),
    sa.Column('blitz_n', sa.Integer(), nullable=True),
    sa.Column('blitz_d', sa.Integer(), nullable=True),
    sa.Column('pass_att', sa.Integer(), nullable=True),
    sa.Column('rush_att', sa.Integer(), nullable=True),
    sa.Column('sacks', sa.Integer(), nullable=True),
    sa.Column('sack_d', sa.Integer(), nullable=True),
    sa.Column('scrambles', sa.Integer(), nullable=True),
    sa.Column('early_n', sa.Integer(), nullable=True),
    sa.Column('early_db', sa.Integer(), nullable=True),
    sa.Column('neu_n', sa.Integer(), nullable=True),
    sa.Column('neu_db', sa.Integer(), nullable=True),
    sa.Column('n_pass_oe', sa.Integer(), nullable=True),
    sa.Column('expl', sa.Integer(), nullable=True),
    sa.Column('turnovers', sa.Integer(), nullable=True),
    sa.Column('shotgun_n', sa.Integer(), nullable=True),
    sa.Column('nohuddle_n', sa.Integer(), nullable=True),
    sa.Column('air_n', sa.Integer(), nullable=True),
    sa.Column('deep_n', sa.Integer(), nullable=True),
    sa.Column('t3_conv', sa.Integer(), nullable=True),
    sa.Column('t3_att', sa.Integer(), nullable=True),
    sa.Column('g4_go', sa.Integer(), nullable=True),
    sa.Column('g4_n', sa.Integer(), nullable=True),
    sa.Column('rz_trips', sa.Integer(), nullable=True),
    sa.Column('rz_td', sa.Integer(), nullable=True),
    sa.Column('pace_n', sa.Integer(), nullable=True),
    sa.Column('npace_n', sa.Integer(), nullable=True),
    sa.Column('pa_n', sa.Integer(), nullable=True),
    sa.Column('pa_d', sa.Integer(), nullable=True),
    sa.Column('scr_n', sa.Integer(), nullable=True),
    sa.Column('scr_d', sa.Integer(), nullable=True),
    sa.Column('rpo_n', sa.Integer(), nullable=True),
    sa.Column('rpo_d', sa.Integer(), nullable=True),
    sa.Column('rush_n', sa.Integer(), nullable=True),
    sa.Column('sum_pass_oe', sa.Float(), nullable=True),
    sa.Column('yards', sa.Float(), nullable=True),
    sa.Column('air_sum', sa.Float(), nullable=True),
    sa.Column('pace_sec', sa.Float(), nullable=True),
    sa.Column('npace_sec', sa.Float(), nullable=True),
    sa.Column('rush_sum', sa.Float(), nullable=True),
    sa.PrimaryKeyConstraint('game_id', 'team', 'side', name=op.f('pk_nflverse_team_game'))
    )
    op.create_index('ix_nflverse_tg_window', 'nflverse_team_game', ['season', 'season_type', 'side', 'team', 'game_date'], unique=False)
    op.create_table('player_prop_history',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('player_id', sa.String(length=50), nullable=False),
    sa.Column('player_name', sa.String(length=100), nullable=False),
    sa.Column('team', sa.String(length=10), nullable=False),
    sa.Column('stat_type', sa.String(length=50), nullable=False),
    sa.Column('line', sa.Float(), nullable=False),
    sa.Column('price', sa.Integer(), nullable=True),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('content_hash', sa.String(length=40), nullable=False),
    sa.Column('fetched_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_player_prop_history'))
    )
    op.create_index('ix_player_prop_history_key', 'player_prop_history', ['game_id', 'sport', 'player_id', 'stat_type', 'fetched_at'], unique=False)
    op.create_table('player_props',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('player_id', sa.String(length=50), nullable=False),
    sa.Column('player_name', sa.String(length=100), nullable=False),
    sa.Column('team', sa.String(length=10), nullable=False),
    sa.Column('stat_type', sa.String(length=50), nullable=False),
    sa.Column('line', sa.Float(), nullable=False),
    sa.Column('price', sa.Integer(), nullable=True),
    sa.Column('source', sa.String(length=50), nullable=True),
    sa.Column('fetched_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_player_props'))
    )
    op.create_index(op.f('ix_player_props_game_id'), 'player_props', ['game_id'], unique=False)
    op.create_index(op.f('ix_player_props_sport'), 'player_props', ['sport'], unique=False)
    op.create_table('players',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('espn_id', sa.String(), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('name', sa.String(), nullable=True),
    sa.Column('search_name', sa.String(), nullable=True),
    sa.Column('first_name', sa.String(), nullable=True),
    sa.Column('last_name', sa.String(), nullable=True),
    sa.Column('position_abbr', sa.String(), nullable=True),
    sa.Column('position_name', sa.String(), nullable=True),
    sa.Column('jersey', sa.String(), nullable=True),
    sa.Column('headshot_url', sa.String(), nullable=True),
    sa.Column('current_team_id', sa.String(), nullable=True),
    sa.Column('current_team_abbr', sa.String(), nullable=True),
    sa.Column('experience_years', sa.Integer(), nullable=True),
    sa.Column('birth_date', sa.Date(), nullable=True),
    sa.Column('height_in', sa.Float(), nullable=True),
    sa.Column('weight_lb', sa.Float(), nullable=True),
    sa.Column('college', sa.String(), nullable=True),
    sa.Column('birth_place', sa.String(), nullable=True),
    sa.Column('draft_year', sa.Integer(), nullable=True),
    sa.Column('draft_round', sa.Integer(), nullable=True),
    sa.Column('draft_pick', sa.Integer(), nullable=True),
    sa.Column('bio_fetched_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_players')),
    sa.UniqueConstraint('espn_id', 'sport', name='uq_player_espn_sport')
    )
    op.create_index(op.f('ix_players_search_name'), 'players', ['search_name'], unique=False)
    op.create_table('predictions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('sport', sa.String(length=10), server_default='nfl', nullable=False),
    sa.Column('game_name', sa.String(length=200), nullable=False),
    sa.Column('prediction_type', sa.String(length=50), nullable=False),
    sa.Column('pick', sa.String(length=50), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=True),
    sa.Column('play_type', sa.String(length=20), nullable=True),
    sa.Column('wager_amount', sa.Float(), server_default='100', nullable=True),
    sa.Column('payout_multiplier', sa.Float(), nullable=True),
    sa.Column('game_start_time', sa.DateTime(), nullable=True),
    sa.Column('is_locked', sa.Boolean(), nullable=True),
    sa.Column('is_correct', sa.Boolean(), nullable=True),
    sa.Column('points_awarded', sa.Integer(), nullable=True),
    sa.Column('line_spread', sa.Float(), nullable=True),
    sa.Column('line_total', sa.Float(), nullable=True),
    sa.Column('scoring_version', sa.Integer(), nullable=True),
    sa.Column('resolved_at', sa.DateTime(), nullable=True),
    sa.Column('void_reason', sa.String(length=40), nullable=True),
    sa.Column('sgp_hits', sa.Integer(), nullable=True),
    sa.Column('sgp_effective_legs', sa.Integer(), nullable=True),
    sa.Column('sgp_total_multiplier', sa.Float(), nullable=True),
    sa.Column('parlay_decimal_placed', sa.Float(), nullable=True),
    sa.Column('parlay_decimal_final', sa.Float(), nullable=True),
    sa.Column('placed_live', sa.Boolean(), nullable=True),
    sa.Column('odds_source', sa.String(length=20), nullable=True),
    sa.Column('odds_provider', sa.String(length=40), nullable=True),
    sa.Column('odds_as_of', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_predictions'))
    )
    op.create_index(op.f('ix_predictions_game_id'), 'predictions', ['game_id'], unique=False)
    op.create_index(op.f('ix_predictions_sport'), 'predictions', ['sport'], unique=False)
    op.create_table('provider_budget_ledger',
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('period_key', sa.String(length=20), nullable=False),
    sa.Column('purpose', sa.String(length=40), nullable=False),
    sa.Column('units_used', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('provider', 'period_key', 'purpose', name=op.f('pk_provider_budget_ledger'))
    )
    op.create_table('provider_health',
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('job_type', sa.String(length=60), nullable=False),
    sa.Column('last_success_at', sa.DateTime(), nullable=True),
    sa.Column('last_failure_at', sa.DateTime(), nullable=True),
    sa.Column('consecutive_failures', sa.Integer(), nullable=False),
    sa.Column('last_error', sa.String(length=200), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('provider', 'job_type', name=op.f('pk_provider_health'))
    )
    op.create_table('provider_health_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=True),
    sa.Column('job_type', sa.String(length=60), nullable=True),
    sa.Column('outcome', sa.String(length=8), nullable=True),
    sa.Column('error', sa.String(length=200), nullable=True),
    sa.Column('at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_provider_health_events'))
    )
    op.create_index('ix_provider_health_events_provider_at', 'provider_health_events', ['provider', 'at'], unique=False)
    op.create_table('provider_id_links',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('entity_type', sa.String(length=10), nullable=False),
    sa.Column('provider_key', sa.String(), nullable=False),
    sa.Column('internal_key', sa.String(), nullable=True),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('match_rule', sa.String(length=20), nullable=False),
    sa.Column('locked', sa.Boolean(), nullable=False),
    sa.Column('conflict', sa.Text(), nullable=True),
    sa.Column('conflict_reviewed_at', sa.DateTime(), nullable=True),
    sa.Column('conflict_reviewed_by', sa.Integer(), nullable=True),
    sa.Column('candidates_json', sa.Text(), nullable=True),
    sa.Column('provider_snapshot_json', sa.Text(), nullable=True),
    sa.Column('decided_by', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_provider_id_links')),
    sa.UniqueConstraint('provider', 'sport', 'entity_type', 'provider_key', name='uq_provider_link_key')
    )
    op.create_index('ix_provider_links_internal', 'provider_id_links', ['provider', 'sport', 'entity_type', 'internal_key'], unique=False)
    op.create_index('ix_provider_links_status', 'provider_id_links', ['status', 'entity_type'], unique=False)
    op.create_index('uq_provider_player_target', 'provider_id_links', ['provider', 'sport', 'entity_type', 'internal_key'], unique=True, sqlite_where=sa.text("entity_type = 'player' AND internal_key IS NOT NULL AND status IN ('auto','confirmed','created')"), postgresql_where=sa.text("entity_type = 'player' AND internal_key IS NOT NULL AND status IN ('auto','confirmed','created')"))
    op.create_table('provider_jobs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=40), nullable=True),
    sa.Column('job_type', sa.String(length=60), nullable=True),
    sa.Column('partition_key', sa.String(length=120), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('max_attempts', sa.Integer(), nullable=False),
    sa.Column('run_after', sa.DateTime(), nullable=False),
    sa.Column('lease_owner', sa.String(), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(), nullable=True),
    sa.Column('cursor_json', sa.Text(), nullable=True),
    sa.Column('last_error', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_provider_jobs'))
    )
    op.create_index('ix_provider_jobs_claim', 'provider_jobs', ['status', 'run_after'], unique=False)
    op.create_index('uq_provider_jobs_active', 'provider_jobs', ['provider', 'job_type', 'partition_key'], unique=True, sqlite_where=sa.text("status IN ('queued','running','failed')"), postgresql_where=sa.text("status IN ('queued','running','failed')"))
    op.create_table('role_audit',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('role', sa.String(length=20), nullable=True),
    sa.Column('action', sa.String(length=8), nullable=True),
    sa.Column('source', sa.String(length=12), nullable=True),
    sa.Column('actor_user_id', sa.Integer(), nullable=True),
    sa.Column('at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_role_audit'))
    )
    op.create_index(op.f('ix_role_audit_user_id'), 'role_audit', ['user_id'], unique=False)
    op.create_table('scheduler_leases',
    sa.Column('name', sa.String(length=40), nullable=False),
    sa.Column('owner', sa.String(), nullable=False),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('name', name=op.f('pk_scheduler_leases'))
    )
    op.create_table('settlement_mismatches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=True),
    sa.Column('espn_game_id', sa.String(), nullable=True),
    sa.Column('other_provider', sa.String(length=40), nullable=True),
    sa.Column('other_provider_game_key', sa.String(), nullable=True),
    sa.Column('other_final_hash', sa.String(length=64), nullable=True),
    sa.Column('espn_home_score', sa.Integer(), nullable=True),
    sa.Column('espn_away_score', sa.Integer(), nullable=True),
    sa.Column('other_home_score', sa.Integer(), nullable=True),
    sa.Column('other_away_score', sa.Integer(), nullable=True),
    sa.Column('home_label', sa.String(), nullable=True),
    sa.Column('away_label', sa.String(), nullable=True),
    sa.Column('status', sa.String(length=14), nullable=True),
    sa.Column('detected_at', sa.DateTime(), nullable=True),
    sa.Column('updated_by', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_settlement_mismatches')),
    sa.UniqueConstraint('sport', 'espn_game_id', 'other_provider', 'other_final_hash', name='uq_settlement_mismatch')
    )
    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('username', sa.String(length=50), nullable=False),
    sa.Column('email', sa.String(length=120), nullable=False),
    sa.Column('email_verified', sa.Boolean(), nullable=True),
    sa.Column('oauth_provider', sa.String(length=50), nullable=True),
    sa.Column('oauth_id', sa.String(length=255), nullable=True),
    sa.Column('display_name', sa.String(length=100), nullable=True),
    sa.Column('avatar_url', sa.String(length=500), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('oauth_id', name=op.f('uq_users_oauth_id'))
    )
    op.create_index(op.f('ix_users_email'), 'users', ['email'], unique=True)
    op.create_index(op.f('ix_users_username'), 'users', ['username'], unique=True)
    op.create_table('auth_sessions',
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('last_reissued_at', sa.DateTime(), nullable=True),
    sa.Column('revoked_at', sa.DateTime(), nullable=True),
    sa.Column('user_agent', sa.String(length=255), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_auth_sessions_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_auth_sessions'))
    )
    op.create_index(op.f('ix_auth_sessions_user_id'), 'auth_sessions', ['user_id'], unique=False)
    op.create_table('betting_bankroll',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('week', sa.Integer(), nullable=False),
    sa.Column('season', sa.Integer(), nullable=False),
    sa.Column('weekly_allotment', sa.Integer(), nullable=True),
    sa.Column('running_balance', sa.Integer(), nullable=True),
    sa.Column('current_balance', sa.Integer(), nullable=True),
    sa.Column('picks_made', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_betting_bankroll_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_betting_bankroll')),
    sa.UniqueConstraint('user_id', 'week', 'season', 'sport', name='uq_bankroll_user_week_season_sport')
    )
    op.create_index(op.f('ix_betting_bankroll_sport'), 'betting_bankroll', ['sport'], unique=False)
    op.create_index(op.f('ix_betting_bankroll_user_id'), 'betting_bankroll', ['user_id'], unique=False)
    op.create_table('leaderboard_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=10), server_default='all', nullable=False),
    sa.Column('week', sa.Integer(), nullable=False),
    sa.Column('season', sa.Integer(), nullable=False),
    sa.Column('total_points', sa.Integer(), nullable=True),
    sa.Column('predictions_made', sa.Integer(), nullable=True),
    sa.Column('predictions_correct', sa.Integer(), nullable=True),
    sa.Column('accuracy', sa.Float(), nullable=True),
    sa.Column('rank', sa.Integer(), nullable=True),
    sa.Column('points_wagered', sa.Integer(), server_default='0', nullable=True),
    sa.Column('points_won', sa.Integer(), server_default='0', nullable=True),
    sa.Column('net_points', sa.Integer(), server_default='0', nullable=True),
    sa.Column('roi', sa.Float(), server_default='0', nullable=True),
    sa.Column('current_streak', sa.Integer(), server_default='0', nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_leaderboard_entries_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_leaderboard_entries'))
    )
    op.create_index(op.f('ix_leaderboard_entries_sport'), 'leaderboard_entries', ['sport'], unique=False)
    op.create_index(op.f('ix_leaderboard_entries_user_id'), 'leaderboard_entries', ['user_id'], unique=False)
    op.create_table('parlay_legs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('prediction_id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=10), nullable=False),
    sa.Column('game_id', sa.String(length=50), nullable=False),
    sa.Column('game_name', sa.String(length=200), nullable=True),
    sa.Column('game_start_time', sa.DateTime(), nullable=True),
    sa.Column('market', sa.String(length=20), nullable=False),
    sa.Column('pick', sa.String(length=50), nullable=False),
    sa.Column('line', sa.Float(), nullable=True),
    sa.Column('odds_at_pick', sa.Integer(), nullable=False),
    sa.Column('decimal_at_pick', sa.Float(), nullable=False),
    sa.Column('leg_status', sa.String(length=10), nullable=False),
    sa.Column('void_reason', sa.String(length=40), nullable=True),
    sa.Column('home_score_final', sa.Integer(), nullable=True),
    sa.Column('away_score_final', sa.Integer(), nullable=True),
    sa.Column('settled_at', sa.DateTime(), nullable=True),
    sa.Column('placed_live', sa.Boolean(), nullable=True),
    sa.Column('odds_source', sa.String(length=20), nullable=True),
    sa.Column('odds_provider', sa.String(length=40), nullable=True),
    sa.Column('odds_as_of', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['prediction_id'], ['predictions.id'], name=op.f('fk_parlay_legs_prediction_id_predictions')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_parlay_legs'))
    )
    op.create_index(op.f('ix_parlay_legs_prediction_id'), 'parlay_legs', ['prediction_id'], unique=False)
    op.create_index('ix_parlay_legs_sport_game', 'parlay_legs', ['sport', 'game_id'], unique=False)
    op.create_table('player_game_stats',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('player_id', sa.Integer(), nullable=False),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('team_id', sa.String(), nullable=True),
    sa.Column('team_abbr', sa.String(), nullable=True),
    sa.Column('opponent_team_id', sa.String(), nullable=True),
    sa.Column('opponent_abbr', sa.String(), nullable=True),
    sa.Column('home_away', sa.String(length=4), nullable=True),
    sa.Column('starter', sa.Boolean(), nullable=True),
    sa.Column('did_not_play', sa.Boolean(), nullable=True),
    sa.Column('sport', sa.String(length=10), nullable=True),
    sa.Column('season', sa.Integer(), nullable=True),
    sa.Column('season_type', sa.Integer(), nullable=True),
    sa.Column('game_date', sa.DateTime(), nullable=True),
    sa.Column('min', sa.Float(), nullable=True),
    sa.Column('pts', sa.Integer(), nullable=True),
    sa.Column('reb', sa.Integer(), nullable=True),
    sa.Column('oreb', sa.Integer(), nullable=True),
    sa.Column('dreb', sa.Integer(), nullable=True),
    sa.Column('ast', sa.Integer(), nullable=True),
    sa.Column('stl', sa.Integer(), nullable=True),
    sa.Column('blk', sa.Integer(), nullable=True),
    sa.Column('tov', sa.Integer(), nullable=True),
    sa.Column('pf', sa.Integer(), nullable=True),
    sa.Column('fgm', sa.Integer(), nullable=True),
    sa.Column('fga', sa.Integer(), nullable=True),
    sa.Column('fg3m', sa.Integer(), nullable=True),
    sa.Column('fg3a', sa.Integer(), nullable=True),
    sa.Column('ftm', sa.Integer(), nullable=True),
    sa.Column('fta', sa.Integer(), nullable=True),
    sa.Column('plus_minus', sa.Integer(), nullable=True),
    sa.Column('pass_cmp', sa.Integer(), nullable=True),
    sa.Column('pass_att', sa.Integer(), nullable=True),
    sa.Column('pass_yds', sa.Integer(), nullable=True),
    sa.Column('pass_td', sa.Integer(), nullable=True),
    sa.Column('pass_int', sa.Integer(), nullable=True),
    sa.Column('pass_sacks', sa.Integer(), nullable=True),
    sa.Column('pass_sack_yds', sa.Integer(), nullable=True),
    sa.Column('pass_rating', sa.Float(), nullable=True),
    sa.Column('rush_att', sa.Integer(), nullable=True),
    sa.Column('rush_yds', sa.Integer(), nullable=True),
    sa.Column('rush_td', sa.Integer(), nullable=True),
    sa.Column('rush_long', sa.Integer(), nullable=True),
    sa.Column('rec', sa.Integer(), nullable=True),
    sa.Column('rec_tgts', sa.Integer(), nullable=True),
    sa.Column('rec_yds', sa.Integer(), nullable=True),
    sa.Column('rec_td', sa.Integer(), nullable=True),
    sa.Column('rec_long', sa.Integer(), nullable=True),
    sa.Column('def_tot', sa.Integer(), nullable=True),
    sa.Column('def_solo', sa.Integer(), nullable=True),
    sa.Column('def_sacks', sa.Float(), nullable=True),
    sa.Column('def_tfl', sa.Float(), nullable=True),
    sa.Column('def_pd', sa.Integer(), nullable=True),
    sa.Column('def_qb_hits', sa.Integer(), nullable=True),
    sa.Column('def_int', sa.Integer(), nullable=True),
    sa.Column('def_int_yds', sa.Integer(), nullable=True),
    sa.Column('def_int_td', sa.Integer(), nullable=True),
    sa.Column('def_ff', sa.Integer(), nullable=True),
    sa.Column('fum_lost', sa.Integer(), nullable=True),
    sa.Column('kick_fgm', sa.Integer(), nullable=True),
    sa.Column('kick_fga', sa.Integer(), nullable=True),
    sa.Column('kick_xpm', sa.Integer(), nullable=True),
    sa.Column('kick_xpa', sa.Integer(), nullable=True),
    sa.Column('kick_pts', sa.Integer(), nullable=True),
    sa.Column('bat_ab', sa.Integer(), nullable=True),
    sa.Column('bat_r', sa.Integer(), nullable=True),
    sa.Column('bat_h', sa.Integer(), nullable=True),
    sa.Column('bat_2b', sa.Integer(), nullable=True),
    sa.Column('bat_3b', sa.Integer(), nullable=True),
    sa.Column('bat_hr', sa.Integer(), nullable=True),
    sa.Column('bat_rbi', sa.Integer(), nullable=True),
    sa.Column('bat_bb', sa.Integer(), nullable=True),
    sa.Column('bat_so', sa.Integer(), nullable=True),
    sa.Column('bat_sb', sa.Integer(), nullable=True),
    sa.Column('bat_hbp', sa.Integer(), nullable=True),
    sa.Column('bat_pitches', sa.Integer(), nullable=True),
    sa.Column('pit_outs', sa.Integer(), nullable=True),
    sa.Column('pit_h', sa.Integer(), nullable=True),
    sa.Column('pit_r', sa.Integer(), nullable=True),
    sa.Column('pit_er', sa.Integer(), nullable=True),
    sa.Column('pit_bb', sa.Integer(), nullable=True),
    sa.Column('pit_k', sa.Integer(), nullable=True),
    sa.Column('pit_hr', sa.Integer(), nullable=True),
    sa.Column('pit_pitches', sa.Integer(), nullable=True),
    sa.Column('pit_strikes', sa.Integer(), nullable=True),
    sa.Column('pit_bf', sa.Integer(), nullable=True),
    sa.Column('raw_json', sa.JSON(), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['games.id'], name=op.f('fk_player_game_stats_game_id_games')),
    sa.ForeignKeyConstraint(['player_id'], ['players.id'], name=op.f('fk_player_game_stats_player_id_players')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_player_game_stats')),
    sa.UniqueConstraint('player_id', 'game_id', name='uq_pgs_player_game')
    )
    op.create_index('ix_pgs_game', 'player_game_stats', ['game_id'], unique=False)
    op.create_index('ix_pgs_opponent', 'player_game_stats', ['opponent_team_id'], unique=False)
    op.create_index('ix_pgs_player_season', 'player_game_stats', ['player_id', 'season'], unique=False)
    op.create_index('ix_pgs_team', 'player_game_stats', ['team_id'], unique=False)
    op.create_table('player_status',
    sa.Column('player_id', sa.Integer(), nullable=False),
    sa.Column('injury_status', sa.String(), nullable=True),
    sa.Column('injury_detail', sa.String(), nullable=True),
    sa.Column('expected_return', sa.String(), nullable=True),
    sa.Column('roster_status', sa.String(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['player_id'], ['players.id'], name=op.f('fk_player_status_player_id_players')),
    sa.PrimaryKeyConstraint('player_id', name=op.f('pk_player_status'))
    )
    op.create_table('provider_link_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('link_id', sa.Integer(), nullable=True),
    sa.Column('event', sa.String(length=30), nullable=True),
    sa.Column('detail_json', sa.Text(), nullable=True),
    sa.Column('actor_user_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['link_id'], ['provider_id_links.id'], name=op.f('fk_provider_link_events_link_id_provider_id_links')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_provider_link_events'))
    )
    op.create_index(op.f('ix_provider_link_events_link_id'), 'provider_link_events', ['link_id'], unique=False)
    op.create_table('settlement_mismatch_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('mismatch_id', sa.Integer(), nullable=True),
    sa.Column('from_status', sa.String(length=14), nullable=True),
    sa.Column('to_status', sa.String(length=14), nullable=True),
    sa.Column('actor_user_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['mismatch_id'], ['settlement_mismatches.id'], name=op.f('fk_settlement_mismatch_events_mismatch_id_settlement_mismatches')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_settlement_mismatch_events'))
    )
    op.create_index(op.f('ix_settlement_mismatch_events_mismatch_id'), 'settlement_mismatch_events', ['mismatch_id'], unique=False)
    op.create_table('sgp_picks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('prediction_id', sa.Integer(), nullable=False),
    sa.Column('player_prop_id', sa.Integer(), nullable=False),
    sa.Column('pick', sa.String(length=10), nullable=False),
    sa.Column('is_correct', sa.Boolean(), nullable=True),
    sa.Column('stat_type', sa.String(length=50), nullable=True),
    sa.Column('line', sa.Float(), nullable=True),
    sa.Column('player_name', sa.String(length=100), nullable=True),
    sa.Column('player_espn_id', sa.String(length=50), nullable=True),
    sa.Column('leg_status', sa.String(length=10), nullable=True),
    sa.Column('actual_value', sa.Float(), nullable=True),
    sa.Column('void_reason', sa.String(length=40), nullable=True),
    sa.Column('settled_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['player_prop_id'], ['player_props.id'], name=op.f('fk_sgp_picks_player_prop_id_player_props')),
    sa.ForeignKeyConstraint(['prediction_id'], ['predictions.id'], name=op.f('fk_sgp_picks_prediction_id_predictions')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_sgp_picks'))
    )
    op.create_index(op.f('ix_sgp_picks_player_prop_id'), 'sgp_picks', ['player_prop_id'], unique=False)
    op.create_index(op.f('ix_sgp_picks_prediction_id'), 'sgp_picks', ['prediction_id'], unique=False)
    op.create_table('team_game_stats',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('team_id', sa.String(), nullable=False),
    sa.Column('team_abbr', sa.String(), nullable=True),
    sa.Column('game_id', sa.Integer(), nullable=False),
    sa.Column('opponent_team_id', sa.String(), nullable=True),
    sa.Column('opponent_abbr', sa.String(), nullable=True),
    sa.Column('home_away', sa.String(length=4), nullable=True),
    sa.Column('sport', sa.String(length=10), nullable=True),
    sa.Column('season', sa.Integer(), nullable=True),
    sa.Column('season_type', sa.Integer(), nullable=True),
    sa.Column('game_date', sa.DateTime(), nullable=True),
    sa.Column('points_for', sa.Integer(), nullable=True),
    sa.Column('points_against', sa.Integer(), nullable=True),
    sa.Column('total_yds', sa.Integer(), nullable=True),
    sa.Column('pass_yds', sa.Integer(), nullable=True),
    sa.Column('rush_yds', sa.Integer(), nullable=True),
    sa.Column('turnovers', sa.Integer(), nullable=True),
    sa.Column('top_seconds', sa.Integer(), nullable=True),
    sa.Column('fgm', sa.Integer(), nullable=True),
    sa.Column('fga', sa.Integer(), nullable=True),
    sa.Column('fg3m', sa.Integer(), nullable=True),
    sa.Column('fg3a', sa.Integer(), nullable=True),
    sa.Column('ftm', sa.Integer(), nullable=True),
    sa.Column('fta', sa.Integer(), nullable=True),
    sa.Column('reb', sa.Integer(), nullable=True),
    sa.Column('ast', sa.Integer(), nullable=True),
    sa.Column('tov', sa.Integer(), nullable=True),
    sa.Column('hits', sa.Integer(), nullable=True),
    sa.Column('home_runs', sa.Integer(), nullable=True),
    sa.Column('walks', sa.Integer(), nullable=True),
    sa.Column('strikeouts', sa.Integer(), nullable=True),
    sa.Column('errors', sa.Integer(), nullable=True),
    sa.Column('lob', sa.Integer(), nullable=True),
    sa.Column('raw_json', sa.JSON(), nullable=True),
    sa.ForeignKeyConstraint(['game_id'], ['games.id'], name=op.f('fk_team_game_stats_game_id_games')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_team_game_stats')),
    sa.UniqueConstraint('team_id', 'game_id', name='uq_tgs_team_game')
    )
    op.create_index('ix_tgs_opponent', 'team_game_stats', ['opponent_team_id'], unique=False)
    op.create_index('ix_tgs_team_season', 'team_game_stats', ['team_id', 'season'], unique=False)
    op.create_table('user_identities',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('provider_user_id', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_identities_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_identities')),
    sa.UniqueConstraint('provider', 'provider_user_id', name='uq_user_identities_provider_user')
    )
    op.create_index(op.f('ix_user_identities_user_id'), 'user_identities', ['user_id'], unique=False)
    op.create_table('user_pinned_metrics',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('sport', sa.String(length=8), nullable=False),
    sa.Column('scope', sa.String(length=8), nullable=False),
    sa.Column('metric_key', sa.String(length=80), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_pinned_metrics_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_pinned_metrics')),
    sa.UniqueConstraint('user_id', 'sport', 'scope', 'metric_key', name='uq_user_pinned_metric')
    )
    op.create_index(op.f('ix_user_pinned_metrics_user_id'), 'user_pinned_metrics', ['user_id'], unique=False)
    op.create_table('user_predictions',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('prediction_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['prediction_id'], ['predictions.id'], name=op.f('fk_user_predictions_prediction_id_predictions')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_predictions_user_id_users')),
    sa.PrimaryKeyConstraint('user_id', 'prediction_id', name=op.f('pk_user_predictions'))
    )
    op.create_table('user_roles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('role', sa.String(length=20), nullable=True),
    sa.Column('source', sa.String(length=12), nullable=True),
    sa.Column('granted_by', sa.Integer(), nullable=True),
    sa.Column('granted_at', sa.DateTime(), nullable=True),
    sa.Column('revoked_at', sa.DateTime(), nullable=True),
    sa.Column('revoked_by', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_roles_user_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_roles')),
    sa.UniqueConstraint('user_id', 'role', name='uq_user_role')
    )
    op.create_index(op.f('ix_user_roles_user_id'), 'user_roles', ['user_id'], unique=False)
    op.execute("""
        CREATE FUNCTION analytics_values_append_only() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'analytics_values is append-only';
        END;
        $$
    """)
    # Row-level triggers preserve append-only values. TRUNCATE does not fire them,
    # so a guarded disposable test database can still be cleaned between tests.
    op.execute("""
        CREATE TRIGGER trg_analytics_values_no_update
        BEFORE UPDATE ON analytics_values FOR EACH ROW
        EXECUTE FUNCTION analytics_values_append_only()
    """)
    op.execute("""
        CREATE TRIGGER trg_analytics_values_no_delete
        BEFORE DELETE ON analytics_values FOR EACH ROW
        EXECUTE FUNCTION analytics_values_append_only()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_analytics_values_no_update ON analytics_values")
    op.execute("DROP TRIGGER trg_analytics_values_no_delete ON analytics_values")
    op.execute("DROP FUNCTION analytics_values_append_only()")
    op.drop_index(op.f('ix_user_roles_user_id'), table_name='user_roles')
    op.drop_table('user_roles')
    op.drop_table('user_predictions')
    op.drop_index(op.f('ix_user_pinned_metrics_user_id'), table_name='user_pinned_metrics')
    op.drop_table('user_pinned_metrics')
    op.drop_index(op.f('ix_user_identities_user_id'), table_name='user_identities')
    op.drop_table('user_identities')
    op.drop_index('ix_tgs_team_season', table_name='team_game_stats')
    op.drop_index('ix_tgs_opponent', table_name='team_game_stats')
    op.drop_table('team_game_stats')
    op.drop_index(op.f('ix_sgp_picks_prediction_id'), table_name='sgp_picks')
    op.drop_index(op.f('ix_sgp_picks_player_prop_id'), table_name='sgp_picks')
    op.drop_table('sgp_picks')
    op.drop_index(op.f('ix_settlement_mismatch_events_mismatch_id'), table_name='settlement_mismatch_events')
    op.drop_table('settlement_mismatch_events')
    op.drop_index(op.f('ix_provider_link_events_link_id'), table_name='provider_link_events')
    op.drop_table('provider_link_events')
    op.drop_table('player_status')
    op.drop_index('ix_pgs_team', table_name='player_game_stats')
    op.drop_index('ix_pgs_player_season', table_name='player_game_stats')
    op.drop_index('ix_pgs_opponent', table_name='player_game_stats')
    op.drop_index('ix_pgs_game', table_name='player_game_stats')
    op.drop_table('player_game_stats')
    op.drop_index('ix_parlay_legs_sport_game', table_name='parlay_legs')
    op.drop_index(op.f('ix_parlay_legs_prediction_id'), table_name='parlay_legs')
    op.drop_table('parlay_legs')
    op.drop_index(op.f('ix_leaderboard_entries_user_id'), table_name='leaderboard_entries')
    op.drop_index(op.f('ix_leaderboard_entries_sport'), table_name='leaderboard_entries')
    op.drop_table('leaderboard_entries')
    op.drop_index(op.f('ix_betting_bankroll_user_id'), table_name='betting_bankroll')
    op.drop_index(op.f('ix_betting_bankroll_sport'), table_name='betting_bankroll')
    op.drop_table('betting_bankroll')
    op.drop_index(op.f('ix_auth_sessions_user_id'), table_name='auth_sessions')
    op.drop_table('auth_sessions')
    op.drop_index(op.f('ix_users_username'), table_name='users')
    op.drop_index(op.f('ix_users_email'), table_name='users')
    op.drop_table('users')
    op.drop_table('settlement_mismatches')
    op.drop_table('scheduler_leases')
    op.drop_index(op.f('ix_role_audit_user_id'), table_name='role_audit')
    op.drop_table('role_audit')
    op.drop_index('uq_provider_jobs_active', table_name='provider_jobs', sqlite_where=sa.text("status IN ('queued','running','failed')"), postgresql_where=sa.text("status IN ('queued','running','failed')"))
    op.drop_index('ix_provider_jobs_claim', table_name='provider_jobs')
    op.drop_table('provider_jobs')
    op.drop_index('uq_provider_player_target', table_name='provider_id_links', sqlite_where=sa.text("entity_type = 'player' AND internal_key IS NOT NULL AND status IN ('auto','confirmed','created')"), postgresql_where=sa.text("entity_type = 'player' AND internal_key IS NOT NULL AND status IN ('auto','confirmed','created')"))
    op.drop_index('ix_provider_links_status', table_name='provider_id_links')
    op.drop_index('ix_provider_links_internal', table_name='provider_id_links')
    op.drop_table('provider_id_links')
    op.drop_index('ix_provider_health_events_provider_at', table_name='provider_health_events')
    op.drop_table('provider_health_events')
    op.drop_table('provider_health')
    op.drop_table('provider_budget_ledger')
    op.drop_index(op.f('ix_predictions_sport'), table_name='predictions')
    op.drop_index(op.f('ix_predictions_game_id'), table_name='predictions')
    op.drop_table('predictions')
    op.drop_index(op.f('ix_players_search_name'), table_name='players')
    op.drop_table('players')
    op.drop_index(op.f('ix_player_props_sport'), table_name='player_props')
    op.drop_index(op.f('ix_player_props_game_id'), table_name='player_props')
    op.drop_table('player_props')
    op.drop_index('ix_player_prop_history_key', table_name='player_prop_history')
    op.drop_table('player_prop_history')
    op.drop_index('ix_nflverse_tg_window', table_name='nflverse_team_game')
    op.drop_table('nflverse_team_game')
    op.drop_index('ix_nflverse_stage_unit', table_name='nflverse_stage')
    op.drop_table('nflverse_stage')
    op.drop_index('ix_nflverse_plays_season_type', table_name='nflverse_plays')
    op.drop_index('ix_nflverse_plays_posteam', table_name='nflverse_plays')
    op.drop_index('ix_nflverse_plays_defteam', table_name='nflverse_plays')
    op.drop_table('nflverse_plays')
    op.drop_index(op.f('ix_nflverse_players_espn_id'), table_name='nflverse_players')
    op.drop_table('nflverse_players')
    op.drop_table('nflverse_player_stats')
    op.drop_index('ix_nflverse_pg_window', table_name='nflverse_player_game')
    op.drop_table('nflverse_player_game')
    op.drop_table('nflverse_ngs')
    op.drop_index(op.f('ix_nflverse_games_espn'), table_name='nflverse_games')
    op.drop_table('nflverse_games')
    op.drop_table('nflverse_ftn_plays')
    op.drop_table('nflverse_assets')
    op.drop_index(op.f('ix_llm_advice_cache_game_id'), table_name='llm_advice_cache')
    op.drop_table('llm_advice_cache')
    op.drop_index('ix_games_sport_season_type', table_name='games')
    op.drop_index('ix_games_box_ingested_at', table_name='games')
    op.drop_table('games')
    op.drop_index('ix_game_odds_history_key', table_name='game_odds_history')
    op.drop_table('game_odds_history')
    op.drop_index('uq_game_odds_game_sport', table_name='game_odds')
    op.drop_index(op.f('ix_game_odds_sport'), table_name='game_odds')
    op.drop_index(op.f('ix_game_odds_game_id'), table_name='game_odds')
    op.drop_table('game_odds')
    op.drop_index(op.f('ix_game_cache_game_id'), table_name='game_cache')
    op.drop_table('game_cache')
    op.drop_table('canonical_entities')
    op.drop_index('ix_analytics_lookup', table_name='analytics_values')
    op.drop_table('analytics_values')
    # ### end Alembic commands ###
