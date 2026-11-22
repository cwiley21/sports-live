"""Phase 15.1 plan 01: provisional publication mode.

Revision ID: p15_1_provisional
Revises: p15_wave_a
Create Date: 2026-11-21

Adds two columns to model_publications: mode (live or provisional) and retire_reason (manual or
interval_rule, nullable).

Why the mode lives on the mutable publication row and not on the insert-only model_versions row:
a frozen version is one fixed recipe that never changes, while publication is a decision about
visibility that is made, retired and remade over time. The same version can be published
provisionally first and later republished once its live record is long enough, so the mode is a
property of the publication, not of the recipe. model_versions stays untouched and insert-only.

The constraint name is written out in full in the frozen naming convention
(ck_<table>_<name>) so the revision never imports application code.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "p15_1_provisional"
down_revision = "p15_wave_a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "model_publications",
        sa.Column("mode", sa.String(length=12), nullable=False, server_default="live"),
    )
    op.create_check_constraint(
        op.f("ck_model_publications_mode_values"), "model_publications", "mode IN ('live', 'provisional')"
    )
    op.add_column("model_publications", sa.Column("retire_reason", sa.String(length=30), nullable=True))


def downgrade() -> None:
    op.drop_column("model_publications", "retire_reason")
    op.drop_constraint(op.f("ck_model_publications_mode_values"), "model_publications", type_="check")
    op.drop_column("model_publications", "mode")
