"""Phase 25.1 plan 01: participation number_of_pass_rushers and defense_man_zone_type.

Revision ID: p25_1_cov
Revises: p22_nfl_data
Create Date: 2026-12-01

Both columns are nullable. The migration never touches the nflverse_assets manifest, so
deploying it re-imports nothing; re-parsing the new columns is an explicit separate step.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "p25_1_cov"
down_revision = "p22_nfl_data"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("nflverse_participation", sa.Column("number_of_pass_rushers", sa.Integer(), nullable=True))
    op.add_column("nflverse_participation", sa.Column("defense_man_zone_type", sa.String(length=30), nullable=True))


def downgrade() -> None:
    op.drop_column("nflverse_participation", "defense_man_zone_type")
    op.drop_column("nflverse_participation", "number_of_pass_rushers")
