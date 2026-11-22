"""Phase 15 Wave A: Analytics Lab schema.

Revision ID: p15_wave_a
Revises: p14_nba_analytics
Create Date: 2026-11-17

Adds 13 columns and one index to nflverse_games, creates the eleven lab tables, and makes five
of them insert-only with row-level triggers.

Why a row-level trigger (not application code) enforces insert-only: the rule then holds for
every writer. A future bug, a one-off script or a psql session is blocked in exactly the same
way, because the database itself refuses the UPDATE or DELETE. The table names that are
protected are live_predictions, live_prediction_grades, weather_forecasts,
player_status_snapshots and model_versions. analytics_values already has its own guard from the
0001_baseline revision (analytics_values_append_only); this revision never touches it.
TRUNCATE does not fire row-level triggers, so the disposable test databases can still be
cleaned between tests.

Game id namespaces: every lab table stores the nflverse game id except player_status_snapshots,
which stores the ESPN game id (join through nflverse_games.espn).

Constraint and index names follow the frozen naming convention in src/models.py and are written
out in full so the revision never imports application code.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "p15_wave_a"
down_revision = "p14_nba_analytics"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INSERT_ONLY_TABLES = (
    "live_predictions",
    "live_prediction_grades",
    "weather_forecasts",
    "player_status_snapshots",
    "model_versions",
)

# (name, type) for the thirteen nflverse_games additions, in model order.
_GAME_COLUMNS = (
    ("gametime", sa.String(length=8)),
    ("kickoff_utc", sa.DateTime(timezone=True)),
    ("spread_line", sa.Float()),
    ("home_spread", sa.Float()),
    ("total_line", sa.Float()),
    ("home_moneyline", sa.Integer()),
    ("away_moneyline", sa.Integer()),
    ("roof", sa.String(length=10)),
    ("surface", sa.String(length=20)),
    ("stadium_id", sa.String(length=20)),
    ("div_game", sa.Integer()),
    ("home_rest", sa.Integer()),
    ("away_rest", sa.Integer()),
)


def _tz(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    # (1) nflverse_games: schedule, venue and closing-line benchmark columns.
    for name, type_ in _GAME_COLUMNS:
        op.add_column("nflverse_games", sa.Column(name, type_, nullable=True))
    op.create_index(
        op.f("ix_nflverse_games_kickoff_utc"), "nflverse_games", ["kickoff_utc"], unique=False,
    )

    # (2) New tables, parents before children.
    op.create_table(
        "weather_forecasts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.String(length=20), nullable=False),
        sa.Column("stadium_id", sa.String(length=20), nullable=True),
        sa.Column("lead_label", sa.String(length=12), nullable=False),
        _tz("fetched_at"),
        _tz("available_at"),
        _tz("forecast_for"),
        sa.Column("temp_f", sa.Float(), nullable=True),
        sa.Column("wind_mph", sa.Float(), nullable=True),
        sa.Column("precip_prob", sa.Float(), nullable=True),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_weather_forecasts")),
        sa.UniqueConstraint("game_id", "lead_label", name="uq_weather_forecast_game_lead"),
    )

    op.create_table(
        "player_status_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        _tz("snapshot_at"),
        sa.Column("label", sa.String(length=12), nullable=False),
        sa.Column("game_id", sa.String(length=50), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("injury_status", sa.String(), nullable=True),
        sa.Column("injury_detail", sa.String(), nullable=True),
        sa.Column("roster_status", sa.String(), nullable=True),
        _tz("source_updated_at", nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_player_status_snapshots")),
        sa.UniqueConstraint("label", "game_id", "player_id", name="uq_player_status_snapshot"),
    )

    op.create_table(
        "pregame_feature_values",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("game_id", sa.String(length=20), nullable=False),
        sa.Column("side", sa.String(length=5), nullable=False),
        sa.Column("feature_key", sa.String(length=60), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        _tz("as_of"),
        _tz("built_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pregame_feature_values")),
        sa.UniqueConstraint(
            "game_id", "side", "feature_key", "as_of", name="uq_pregame_feature_value",
        ),
    )
    op.create_index(
        op.f("ix_pregame_feature_values_game_id"), "pregame_feature_values", ["game_id"],
        unique=False,
    )

    op.create_table(
        "rating_fits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sport", sa.String(length=5), nullable=False),
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("week", sa.Integer(), nullable=False),
        _tz("cutoff_utc"),
        sa.Column("alpha", sa.Float(), nullable=False),
        sa.Column("n_plays_pass", sa.Integer(), nullable=True),
        sa.Column("n_plays_rush", sa.Integer(), nullable=True),
        sa.Column("n_games", sa.Integer(), nullable=True),
        sa.Column("params_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        _tz("fitted_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rating_fits")),
        sa.UniqueConstraint("sport", "kind", "season", "week", name="uq_rating_fit_key"),
    )

    op.create_table(
        "rating_values",
        sa.Column("fit_id", sa.Integer(), nullable=False),
        sa.Column("team", sa.String(length=4), nullable=False),
        sa.Column("unit", sa.String(length=5), nullable=False),
        sa.Column("off_value", sa.Float(), nullable=False),
        sa.Column("def_value", sa.Float(), nullable=False),
        sa.ForeignKeyConstraint(
            ["fit_id"], ["rating_fits.id"],
            name=op.f("fk_rating_values_fit_id_rating_fits"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("fit_id", "team", "unit", name=op.f("pk_rating_values")),
    )

    op.create_table(
        "lab_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("model_key", sa.String(length=60), nullable=False),
        sa.Column("spec_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("spec_hash", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("metrics_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(length=60), nullable=True),
        _tz("created_at"),
        _tz("started_at", nullable=True),
        _tz("finished_at", nullable=True),
        sa.ForeignKeyConstraint(
            ["job_id"], ["provider_jobs.id"], name=op.f("fk_lab_runs_job_id_provider_jobs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lab_runs")),
    )

    op.create_table(
        "backtest_predictions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.String(length=20), nullable=False),
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("week", sa.Integer(), nullable=False),
        _tz("kickoff_utc"),
        sa.Column("p_home", sa.Float(), nullable=False),
        sa.Column("pred_margin", sa.Float(), nullable=True),
        sa.Column("y_home_win", sa.Integer(), nullable=False),
        sa.Column("y_home_margin", sa.Float(), nullable=False),
        sa.Column("p_market", sa.Float(), nullable=True),
        sa.Column("p_elo", sa.Float(), nullable=True),
        sa.Column("p_const", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["lab_runs.id"], name=op.f("fk_backtest_predictions_run_id_lab_runs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_backtest_predictions")),
        sa.UniqueConstraint("run_id", "game_id", name="uq_backtest_prediction_run_game"),
    )

    op.create_table(
        "model_versions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("model_key", sa.String(length=60), nullable=False),
        sa.Column("variant", sa.String(length=12), nullable=False),
        sa.Column("sport", sa.String(length=5), nullable=False),
        sa.Column("target", sa.String(length=30), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("spec_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("spec_hash", sa.String(length=64), nullable=True),
        sa.Column("recipe_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("training_window_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("backtest_run_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(length=60), nullable=False),
        _tz("created_at"),
        sa.ForeignKeyConstraint(
            ["backtest_run_id"], ["lab_runs.id"],
            name=op.f("fk_model_versions_backtest_run_id_lab_runs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_versions")),
        sa.UniqueConstraint("model_key", "version", name="uq_model_version_key_version"),
    )

    op.create_table(
        "model_publications",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("model_version_id", sa.Integer(), nullable=False),
        sa.Column("published_by", sa.String(length=60), nullable=False),
        _tz("published_at"),
        _tz("retired_at", nullable=True),
        sa.Column("retired_by", sa.String(length=60), nullable=True),
        sa.Column("gate_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(
            ["model_version_id"], ["model_versions.id"],
            name=op.f("fk_model_publications_model_version_id_model_versions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_publications")),
    )

    op.create_table(
        "live_predictions",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("model_version_id", sa.Integer(), nullable=False),
        sa.Column("game_id", sa.String(length=20), nullable=False),
        sa.Column("p_home", sa.Float(), nullable=False),
        sa.Column("pred_margin", sa.Float(), nullable=True),
        sa.Column("market_prob", sa.Float(), nullable=True),
        sa.Column("market_source", sa.String(length=30), nullable=True),
        _tz("market_fetched_at", nullable=True),
        sa.Column("features_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("fit_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        _tz("created_at"),
        sa.ForeignKeyConstraint(
            ["model_version_id"], ["model_versions.id"],
            name=op.f("fk_live_predictions_model_version_id_model_versions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_live_predictions")),
        sa.UniqueConstraint("model_version_id", "game_id", name="uq_live_prediction_version_game"),
    )

    op.create_table(
        "live_prediction_grades",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("prediction_id", sa.BigInteger(), nullable=False),
        sa.Column("home_won", sa.Integer(), nullable=False),
        sa.Column("brier", sa.Float(), nullable=False),
        sa.Column("brier_market", sa.Float(), nullable=True),
        sa.Column("logloss", sa.Float(), nullable=False),
        _tz("graded_at"),
        sa.ForeignKeyConstraint(
            ["prediction_id"], ["live_predictions.id"],
            name=op.f("fk_live_prediction_grades_prediction_id_live_predictions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_live_prediction_grades")),
        sa.UniqueConstraint(
            "prediction_id", name=op.f("uq_live_prediction_grades_prediction_id"),
        ),
    )

    # (3) One shared trigger function. The message contains "append-only" (tests match on it).
    op.execute("""
        CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION USING MESSAGE = 'append-only table: ' || TG_TABLE_NAME;
        END;
        $$
    """)

    # (4) One BEFORE UPDATE OR DELETE trigger per insert-only table. TRUNCATE is not covered.
    for table in INSERT_ONLY_TABLES:
        op.execute(f"""
            CREATE TRIGGER {table}_no_mutation
            BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW
            EXECUTE FUNCTION forbid_mutation()
        """)


def downgrade() -> None:
    for table in INSERT_ONLY_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {table}_no_mutation ON {table}")

    op.drop_table("live_prediction_grades")
    op.drop_table("live_predictions")
    op.drop_table("model_publications")
    op.drop_table("model_versions")
    op.drop_table("backtest_predictions")
    op.drop_table("lab_runs")
    op.drop_table("rating_values")
    op.drop_table("rating_fits")
    op.drop_index(op.f("ix_pregame_feature_values_game_id"), table_name="pregame_feature_values")
    op.drop_table("pregame_feature_values")
    op.drop_table("player_status_snapshots")
    op.drop_table("weather_forecasts")

    op.drop_index(op.f("ix_nflverse_games_kickoff_utc"), table_name="nflverse_games")
    for name, _type in reversed(_GAME_COLUMNS):
        op.drop_column("nflverse_games", name)

    # Nothing else uses the function once the five triggers and their tables are gone.
    op.execute("DROP FUNCTION IF EXISTS forbid_mutation()")
