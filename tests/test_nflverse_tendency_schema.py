"""Phase 12.1 plan 01: new pbp/stats columns, FTN guard, team-game counters, migration."""

from pathlib import Path

from src.models import NflverseTeamGame
from src.nflverse import columns as COL
from src.nflverse.parse import (
    ParseReport,
    parse_ftn,
    parse_pbp,
    parse_stats,
    stream_rows,
)

FIX = Path(__file__).parent / "fixtures" / "nflverse"

NEW_PBP = (
    "shotgun", "no_huddle", "fixed_drive", "fixed_drive_result", "half_seconds_remaining",
    "third_down_converted", "third_down_failed",
)
NEW_STATS = ("passing_yards", "passing_tds", "rushing_yards", "receiving_yards")
TEAM_COUNTERS = (
    "pass_att rush_att sacks sack_d scrambles early_n early_db neu_n neu_db n_pass_oe expl "
    "turnovers shotgun_n nohuddle_n air_n deep_n t3_conv t3_att g4_go g4_n rz_trips rz_td "
    "pace_n npace_n pa_n pa_d scr_n scr_d rpo_n rpo_d rush_n sum_pass_oe yards air_sum "
    "pace_sec npace_sec rush_sum"
).split()


def test_column_tuples():
    assert len(COL.PBP_COLUMNS) == 57
    assert COL.PBP_COLUMNS[-11:-4] == NEW_PBP
    assert COL.PBP_COLUMNS[-4:] == ("pass_location", "pass_length", "run_location", "run_gap")
    assert len(COL.FTN_COLUMNS) == 13
    assert COL.FTN_COLUMNS[-3:] == ("starting_hash", "n_defense_box", "qb_location")
    assert COL.STATS_COLUMNS[-4:] == NEW_STATS


def test_parse_pbp_new_columns_typed():
    rows = list(parse_pbp(stream_rows(FIX / "pbp_2025_excerpt.csv.gz", COL.PBP_COLUMNS)))
    assert rows and all(len(r) >= 57 and set(NEW_PBP) <= set(r) for r in rows)
    for r in rows:
        for c in ("shotgun", "no_huddle", "fixed_drive", "third_down_converted",
                  "third_down_failed"):
            assert r[c] is None or isinstance(r[c], int)
        assert r["half_seconds_remaining"] is None or isinstance(
            r["half_seconds_remaining"], float
        )
        assert r["fixed_drive_result"] is None or isinstance(r["fixed_drive_result"], str)


def test_parse_stats_new_columns_float():
    wanted = COL.STATS_COLUMNS
    rows = list(parse_stats(
        stream_rows(FIX / "stats_player_week_2025_excerpt.csv", wanted), "REG", "week"
    ))
    assert rows
    for r in rows:
        for c in NEW_STATS:
            assert r[c] is None or isinstance(r[c], float)


def _ftn_row(n_rushers, play="1"):
    return {
        "nflverse_game_id": "2025_01_A_B", "nflverse_play_id": play, "season": "2025",
        "week": "1", "n_blitzers": "2", "n_pass_rushers": str(n_rushers),
        "is_play_action": "0", "is_screen_pass": "0", "is_rpo": "0", "is_no_huddle": "0",
    }


def test_ftn_pass_rushers_range_guard():
    rep = ParseReport()
    rows = [_ftn_row(12, "1"), _ftn_row(-1, "2"), _ftn_row(0, "3"), _ftn_row(11, "4")]
    out = list(parse_ftn(rows, rep))
    assert [r["n_pass_rushers"] for r in out] == [None, None, 0, 11]
    assert rep.ftn_out_of_range == 2


def test_team_game_counters_default_null():
    cols = NflverseTeamGame.__table__.columns
    assert len(TEAM_COUNTERS) == 37
    for name in TEAM_COUNTERS:
        col = cols[name]
        assert col.nullable and col.default is None and col.server_default is None, name


# ---- PostgreSQL baseline ----------------------------------------------------

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from src.core.migrations import upgrade_to_head
from src.models import NflverseAsset
from tests._pgdb import pg_engine

OLD_STAMP = datetime(2020, 1, 1)


def _table_cols(eng, table):
    with eng.connect() as connection:
        return set(connection.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=:table"
        ), {"table": table}).scalars())


def test_baseline_has_tendency_columns():
    """Alembic owns the complete schema, replacing legacy ALTER TABLE tests."""
    eng = pg_engine()
    assert set(NEW_PBP) <= _table_cols(eng, "nflverse_plays")
    assert set(NEW_STATS) <= _table_cols(eng, "nflverse_player_stats")
    assert set(TEAM_COUNTERS) <= _table_cols(eng, "nflverse_team_game")


def test_repeated_upgrade_preserves_assets_and_does_not_schedule_repairs():
    """Re-import repairs belong to copy preflight, never startup migrations."""
    eng = pg_engine()
    with Session(eng) as session:
        for dataset, partition in (("pbp", "2024"), ("pbp", "2025"), ("stats", "2025"),
                                   ("ngs", "all"), ("ftn", "2025"), ("ref", "all")):
            session.add(NflverseAsset(
                dataset=dataset, partition=partition, sha256="x", activated_at=OLD_STAMP,
                row_count=10, state="active", upstream_sha256="u",
                upstream_seen_at=OLD_STAMP, generation=3))
        session.commit()
    before = {table: _table_cols(eng, table) for table in (
        "nflverse_plays", "nflverse_player_stats", "nflverse_team_game")}
    upgrade_to_head(eng.url)
    upgrade_to_head(eng.url)
    assert before == {table: _table_cols(eng, table) for table in before}
    with Session(eng) as session:
        rows = session.query(NflverseAsset).all()
        assert len(rows) == 6
        for row in rows:
            assert (row.sha256, row.activated_at, row.row_count, row.state,
                    row.upstream_sha256, row.upstream_seen_at, row.generation) == (
                        "x", OLD_STAMP, 10, "active", "u", OLD_STAMP, 3)
