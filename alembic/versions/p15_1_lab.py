"""Phase 15.1 plan 12: run visibility and progress, builder predictions, typed live values, exports, prop ledger.

Revision ID: p15_1_lab
Revises: p15_1_provisional
Create Date: 2026-11-21

Run visibility lives on the mutable lab_runs row and export expiry on the mutable lab_exports row,
because model_versions and live predictions stay insert-only. model_versions gains artifact_json
(written only at insert). player_status_snapshots gains two nullable columns copied at capture time
(ADD COLUMN does not fire the row-level mutation triggers). Constraint names are written out in the
frozen naming convention so the revision never imports application code.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "p15_1_lab"
down_revision = "p15_1_provisional"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The shared forbid_mutation() function is created by p15_wave_a and reused, never redefined.
INSERT_ONLY_TABLES = ("live_value_predictions", "live_value_grades", "lab_prop_windows")


def _tz(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    # --- Task 1: run and artifact columns ---
    op.add_column("lab_runs", sa.Column("visibility", sa.String(length=8), nullable=False, server_default="private"))
    op.create_check_constraint(
        op.f("ck_lab_runs_visibility_values"), "lab_runs", "visibility IN ('private', 'public')"
    )
    op.add_column("lab_runs", sa.Column("progress_json", postgresql.JSONB(), nullable=True))
    op.add_column("lab_runs", sa.Column("time_limit_seconds", sa.Integer(), nullable=True))
    op.add_column("model_versions", sa.Column("artifact_json", postgresql.JSONB(), nullable=True))
    op.add_column("player_status_snapshots", sa.Column("team_abbr", sa.String(length=10), nullable=True))
    op.add_column("player_status_snapshots", sa.Column("position_abbr", sa.String(length=10), nullable=True))

    # --- Task 2: new tables ---
    op.create_table(
        "lab_run_predictions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.String(length=20), nullable=False),
        sa.Column("entity_id", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("season", sa.Integer(), nullable=True),
        sa.Column("block", sa.Integer(), nullable=True),
        _tz("kickoff_utc"),
        sa.Column("y", sa.Float(), nullable=True),
        sa.Column("y_hat", sa.Float(), nullable=True),
        sa.Column("p", sa.Float(), nullable=True),
        sa.Column("p_market", sa.Float(), nullable=True),
        sa.Column("p_elo", sa.Float(), nullable=True),
        sa.Column("p_const", sa.Float(), nullable=True),
        sa.Column("extra_json", postgresql.JSONB(), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["lab_runs.id"], name=op.f("fk_lab_run_predictions_run_id_lab_runs")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lab_run_predictions")),
        sa.UniqueConstraint("run_id", "game_id", "entity_id", name=op.f("uq_lab_run_predictions_run_id_game_id_entity_id")),
    )
    op.create_index(op.f("ix_lab_run_predictions_run_id"), "lab_run_predictions", ["run_id"])

    op.create_table(
        "live_value_predictions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("model_version_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.String(length=50), nullable=False),
        sa.Column("entity_id", sa.String(length=40), nullable=False, server_default=""),
        sa.Column("pred_value", sa.Float(), nullable=False),
        sa.Column("line_value", sa.Float(), nullable=True),
        sa.Column("line_source", sa.String(length=30), nullable=True),
        _tz("line_fetched_at"),
        sa.Column("features_json", postgresql.JSONB(), nullable=True),
        _tz("created_at", nullable=False),
        sa.ForeignKeyConstraint(
            ["model_version_id"], ["model_versions.id"],
            name=op.f("fk_live_value_predictions_model_version_id_model_versions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_live_value_predictions")),
        sa.UniqueConstraint(
            "model_version_id", "game_id", "entity_id",
            name=op.f("uq_live_value_predictions_model_version_id_game_id_entity_id"),
        ),
    )

    op.create_table(
        "live_value_grades",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("prediction_id", sa.BigInteger(), nullable=False),
        sa.Column("actual_value", sa.Float(), nullable=False),
        sa.Column("abs_error", sa.Float(), nullable=False),
        sa.Column("sq_error", sa.Float(), nullable=False),
        sa.Column("line_abs_error", sa.Float(), nullable=True),
        _tz("graded_at", nullable=False),
        sa.ForeignKeyConstraint(
            ["prediction_id"], ["live_value_predictions.id"], ondelete="RESTRICT",
            name=op.f("fk_live_value_grades_prediction_id_live_value_predictions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_live_value_grades")),
        sa.UniqueConstraint("prediction_id", name=op.f("uq_live_value_grades_prediction_id")),
    )

    op.create_table(
        "lab_exports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.String(length=60), nullable=False),
        sa.Column("dataset", sa.String(length=40), nullable=False),
        sa.Column("format", sa.String(length=10), nullable=False),
        sa.Column("filters_json", postgresql.JSONB(), nullable=True),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("file_token", sa.String(length=64), nullable=True),
        sa.Column("file_ext", sa.String(length=8), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("error", sa.String(length=200), nullable=True),
        _tz("created_at", nullable=False),
        _tz("started_at"),
        _tz("finished_at"),
        _tz("expires_at"),
        sa.ForeignKeyConstraint(["job_id"], ["provider_jobs.id"], name=op.f("fk_lab_exports_job_id_provider_jobs")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lab_exports")),
        sa.UniqueConstraint("file_token", name=op.f("uq_lab_exports_file_token")),
    )
    op.create_index(op.f("ix_lab_exports_requested_by_status"), "lab_exports", ["requested_by", "status"])

    op.create_table(
        "lab_prop_windows",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sport", sa.String(length=10), nullable=False),
        sa.Column("game_id", sa.String(length=50), nullable=False),
        sa.Column("label", sa.String(length=12), nullable=False),
        _tz("captured_at", nullable=False),
        sa.Column("n_props", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lab_prop_windows")),
        sa.UniqueConstraint("sport", "game_id", "label", name=op.f("uq_lab_prop_windows_sport_game_id_label")),
    )

    for table in INSERT_ONLY_TABLES:
        op.execute(f"""
            CREATE TRIGGER {table}_no_mutation
            BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW
            EXECUTE FUNCTION forbid_mutation()
        """)


def downgrade() -> None:
    for table in reversed(INSERT_ONLY_TABLES):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_no_mutation ON {table}")
    op.drop_table("lab_prop_windows")
    op.drop_index(op.f("ix_lab_exports_requested_by_status"), table_name="lab_exports")
    op.drop_table("lab_exports")
    op.drop_table("live_value_grades")
    op.drop_table("live_value_predictions")
    op.drop_index(op.f("ix_lab_run_predictions_run_id"), table_name="lab_run_predictions")
    op.drop_table("lab_run_predictions")

    op.drop_column("player_status_snapshots", "position_abbr")
    op.drop_column("player_status_snapshots", "team_abbr")
    op.drop_column("model_versions", "artifact_json")
    op.drop_column("lab_runs", "time_limit_seconds")
    op.drop_column("lab_runs", "progress_json")
    op.drop_constraint(op.f("ck_lab_runs_visibility_values"), "lab_runs", type_="check")
    op.drop_column("lab_runs", "visibility")
