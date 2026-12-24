"""Phase 31 plan 01: per-provider unique decided link per ESPN game and team.

Revision ID: p31_id_map
Revises: p25_1_cov
Create Date: 2026-12-08

Partial unique index on provider_id_links, scoped per provider so existing nflverse links do
not block a fallback provider. Production application is owner-gated: run
scripts/id_map_dup_probe.py first (must exit 0).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "p31_id_map"
down_revision = "p25_1_cov"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PREDICATE = ("entity_type IN ('game','team') AND internal_key IS NOT NULL "
              "AND status IN ('auto','confirmed','created')")


def upgrade() -> None:
    op.create_index(
        "uq_provider_game_team_target", "provider_id_links",
        ["provider", "sport", "entity_type", "internal_key"], unique=True,
        sqlite_where=sa.text(_PREDICATE), postgresql_where=sa.text(_PREDICATE))


def downgrade() -> None:
    op.drop_index("uq_provider_game_team_target", table_name="provider_id_links")
