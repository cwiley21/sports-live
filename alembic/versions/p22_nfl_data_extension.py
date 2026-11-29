"""Phase 22 plan 01: nflverse pass/run location columns, FTN box/hash columns, participation table.

Revision ID: p22_nfl_data
Revises: p15_1_lab
Create Date: 2026-11-28

All new columns are nullable. The migration never touches the nflverse_assets manifest, so
deploying it re-imports nothing; re-parsing the new columns is an explicit local step.
Constraint and index names are written out so the revision never imports application code.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "p22_nfl_data"
down_revision = "p15_1_lab"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PBP_NEW = ("pass_location", "pass_length", "run_location", "run_gap")


def upgrade() -> None:
    for name in PBP_NEW:
        op.add_column("nflverse_plays", sa.Column(name, sa.String(length=10), nullable=True))
    op.add_column("nflverse_ftn_plays", sa.Column("starting_hash", sa.String(length=20), nullable=True))
    op.add_column("nflverse_ftn_plays", sa.Column("n_defense_box", sa.Integer(), nullable=True))
    op.add_column("nflverse_ftn_plays", sa.Column("qb_location", sa.String(length=20), nullable=True))
    op.create_table(
        "nflverse_participation",
        sa.Column("nflverse_game_id", sa.String(length=20), nullable=False),
        sa.Column("play_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("route", sa.String(length=40), nullable=True),
        sa.Column("was_pressure", sa.Integer(), nullable=True),
        sa.Column("defense_coverage_type", sa.String(length=30), nullable=True),
        sa.PrimaryKeyConstraint("nflverse_game_id", "play_id", name=op.f("pk_nflverse_participation")),
    )
    op.create_index("ix_nflverse_participation_season", "nflverse_participation", ["season"])


def downgrade() -> None:
    op.drop_index("ix_nflverse_participation_season", table_name="nflverse_participation")
    op.drop_table("nflverse_participation")
    for name in ("qb_location", "n_defense_box", "starting_hash"):
        op.drop_column("nflverse_ftn_plays", name)
    for name in reversed(PBP_NEW):
        op.drop_column("nflverse_plays", name)
