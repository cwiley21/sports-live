"""Phase 14: NBA advanced-analytics tables.

Revision ID: p14_nba_analytics
Revises: 0001_baseline
Create Date: 2026-11-17

Creates nba_team_game, nba_player_game, nba_lineup_season, nba_shot and
nba_shot_league_zone. Counters only; no foreign keys to the ESPN tables.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "p14_nba_analytics"
down_revision = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _counter(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "nba_team_game",
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.String(), nullable=False),
        sa.Column("opp_team_id", sa.String(), nullable=True),
        sa.Column("season", sa.Integer(), nullable=True),
        sa.Column("season_type", sa.Integer(), nullable=True),
        sa.Column("game_date", sa.DateTime(), nullable=True),
        sa.Column("is_home", sa.Boolean(), nullable=True),
        _counter("fga"), _counter("fgm"), _counter("fg3m"), _counter("fta"),
        _counter("ftm"), _counter("oreb"), _counter("tov"), _counter("pts"),
        _counter("opp_fga"), _counter("opp_fgm"), _counter("opp_fg3m"), _counter("opp_fta"),
        _counter("opp_ftm"), _counter("opp_oreb"), _counter("opp_tov"), _counter("opp_pts"),
        sa.Column("team_min", sa.Integer(), nullable=True),
        sa.Column("ot_periods", sa.Integer(), nullable=False),
        sa.Column("poss_game", sa.Float(), nullable=True),
        sa.Column("calc_version", sa.Integer(), nullable=False),
        sa.Column("built_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("game_id", "team_id", name="pk_nba_team_game"),
    )
    op.create_index(
        "ix_nba_tg_window", "nba_team_game", ["season", "season_type", "team_id", "game_date"],
    )

    op.create_table(
        "nba_player_game",
        sa.Column("game_id", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.String(), nullable=True),
        sa.Column("season", sa.Integer(), nullable=True),
        sa.Column("season_type", sa.Integer(), nullable=True),
        sa.Column("game_date", sa.DateTime(), nullable=True),
        sa.Column("minutes", sa.Float(), nullable=False),
        _counter("pts"), _counter("fga"), _counter("fgm"), _counter("fg3m"),
        _counter("fta"), _counter("ftm"), _counter("ast"), _counter("tov"),
        sa.Column("team_min", sa.Integer(), nullable=True),
        _counter("team_fga"), _counter("team_fgm"), _counter("team_fta"), _counter("team_tov"),
        sa.Column("calc_version", sa.Integer(), nullable=False),
        sa.Column("built_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("game_id", "player_id", name="pk_nba_player_game"),
    )
    op.create_index(
        "ix_nba_pg_window", "nba_player_game", ["season", "season_type", "player_id", "game_date"],
    )
    op.create_index("ix_nba_pg_team_game", "nba_player_game", ["team_id", "game_id"])

    op.create_table(
        "nba_lineup_season",
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("season_type", sa.Integer(), nullable=False),
        sa.Column("nba_team_id", sa.String(), nullable=False),
        sa.Column("group_id", sa.String(), nullable=False),
        sa.Column("player_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("group_name", sa.Text(), nullable=True),
        sa.Column("minutes", sa.Float(), nullable=True),
        sa.Column("gp", sa.Integer(), nullable=True),
        sa.Column("poss", sa.Float(), nullable=True),
        sa.Column("off_rating", sa.Float(), nullable=True),
        sa.Column("def_rating", sa.Float(), nullable=True),
        sa.Column("net_rating", sa.Float(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint(
            "season", "season_type", "nba_team_id", "group_id", name="pk_nba_lineup_season",
        ),
    )

    op.create_table(
        "nba_shot",
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("season_type", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.String(), nullable=False),
        sa.Column("game_event_id", sa.Integer(), nullable=False),
        sa.Column("nba_player_id", sa.String(), nullable=False),
        sa.Column("nba_team_id", sa.String(), nullable=True),
        sa.Column("loc_x", sa.Integer(), nullable=True),
        sa.Column("loc_y", sa.Integer(), nullable=True),
        sa.Column("made", sa.Boolean(), nullable=True),
        sa.Column("shot_type", sa.String(), nullable=True),
        sa.Column("zone_basic", sa.String(), nullable=True),
        sa.Column("zone_area", sa.String(), nullable=True),
        sa.Column("zone_range", sa.String(), nullable=True),
        sa.Column("distance_ft", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint(
            "season", "season_type", "game_id", "game_event_id", "nba_player_id",
            name="pk_nba_shot",
        ),
    )
    op.create_index(
        "ix_nba_shot_player", "nba_shot", ["season", "season_type", "nba_player_id"],
    )
    op.create_index(
        "ix_nba_shot_team", "nba_shot", ["season", "season_type", "nba_team_id"],
    )

    op.create_table(
        "nba_shot_league_zone",
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("season_type", sa.Integer(), nullable=False),
        sa.Column("zone_basic", sa.String(), nullable=False),
        sa.Column("fga", sa.Integer(), nullable=False),
        sa.Column("fgm", sa.Integer(), nullable=False),
        sa.Column("fg_pct", sa.Float(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint(
            "season", "season_type", "zone_basic", name="pk_nba_shot_league_zone",
        ),
    )


def downgrade() -> None:
    op.drop_table("nba_shot_league_zone")
    op.drop_index("ix_nba_shot_team", table_name="nba_shot")
    op.drop_index("ix_nba_shot_player", table_name="nba_shot")
    op.drop_table("nba_shot")
    op.drop_table("nba_lineup_season")
    op.drop_index("ix_nba_pg_team_game", table_name="nba_player_game")
    op.drop_index("ix_nba_pg_window", table_name="nba_player_game")
    op.drop_table("nba_player_game")
    op.drop_index("ix_nba_tg_window", table_name="nba_team_game")
    op.drop_table("nba_team_game")
