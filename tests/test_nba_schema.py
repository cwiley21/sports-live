"""Phase 14 schema: tables built by `alembic upgrade head` match the ORM declarations."""
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
import pytest
from sqlalchemy import inspect

import src.nba_analytics.models  # noqa: F401  (registers the tables on Base.metadata)
from src.models import Base

EXPECTED_PKS = {
    "nba_team_game": ["game_id", "team_id"],
    "nba_player_game": ["game_id", "player_id"],
    "nba_lineup_season": ["season", "season_type", "nba_team_id", "group_id"],
    "nba_shot": ["season", "season_type", "game_id", "game_event_id", "nba_player_id"],
    "nba_shot_league_zone": ["season", "season_type", "zone_basic"],
}

EXPECTED_INDEXES = {
    "nba_team_game": {"ix_nba_tg_window": ["season", "season_type", "team_id", "game_date"]},
    "nba_player_game": {
        "ix_nba_pg_window": ["season", "season_type", "player_id", "game_date"],
        "ix_nba_pg_team_game": ["team_id", "game_id"],
    },
    "nba_shot": {
        "ix_nba_shot_player": ["season", "season_type", "nba_player_id"],
        "ix_nba_shot_team": ["season", "season_type", "nba_team_id"],
    },
}


@pytest.fixture
def insp(pg_db_engine):
    return inspect(pg_db_engine)


def test_all_five_tables_exist(insp):
    assert set(EXPECTED_PKS) <= set(insp.get_table_names())


@pytest.mark.parametrize("table", sorted(EXPECTED_PKS))
def test_primary_keys(insp, table):
    assert insp.get_pk_constraint(table)["constrained_columns"] == EXPECTED_PKS[table]


@pytest.mark.parametrize("table", sorted(EXPECTED_INDEXES))
def test_named_indexes(insp, table):
    found = {ix["name"]: ix["column_names"] for ix in insp.get_indexes(table)}
    for name, cols in EXPECTED_INDEXES[table].items():
        assert found.get(name) == cols


def test_team_game_carries_phase_15_inputs(insp):
    cols = {c["name"] for c in insp.get_columns("nba_team_game")}
    assert {"poss_game", "pts", "opp_pts", "ot_periods", "team_min"} <= cols


def test_id_types_match_espn_tables(insp):
    """Joins to games / player_game_stats / team_game_stats need no casts."""
    def types(table):
        return {c["name"]: str(c["type"]) for c in insp.get_columns(table)}
    games, pgs, tgs = types("games"), types("player_game_stats"), types("team_game_stats")
    ntg, npg = types("nba_team_game"), types("nba_player_game")
    assert ntg["game_id"] == games["id"] and npg["game_id"] == games["id"]
    assert npg["player_id"] == pgs["player_id"]
    assert ntg["team_id"] == tgs["team_id"] and npg["team_id"] == tgs["team_id"]
    assert ntg["season"] == games["season"] and ntg["season_type"] == games["season_type"]


def test_no_foreign_keys_to_espn_tables(insp):
    for table in EXPECTED_PKS:
        assert insp.get_foreign_keys(table) == []


def test_lineup_player_ids_is_jsonb(insp):
    col = {c["name"]: c for c in insp.get_columns("nba_lineup_season")}["player_ids"]
    assert str(col["type"]) == "JSONB"


def test_revision_matches_orm(pg_db_engine):
    """No metadata drift for nba_ tables (names, types, nullability, indexes, PKs)."""
    def only_nba(obj, name, type_, reflected, compare_to):
        if type_ == "table":
            return name.startswith("nba_")
        table = getattr(obj, "table", None)
        return table is None or table.name.startswith("nba_")

    with pg_db_engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={
            "compare_type": True, "compare_server_default": True, "include_object": only_nba,
        })
        assert compare_metadata(ctx, Base.metadata) == []
