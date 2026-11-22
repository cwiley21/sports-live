"""Every schedule column added in 15-01 must actually LAND in nflverse_games (T-15-08).

`load._clean` keeps only the keys that are model columns and silently drops the rest. That is
good for safety and terrible for a typo: a parser key with the wrong name would vanish without an
error. This test drives the real load path (parse -> stage_chunk -> read_stage -> _validate ->
delete scope -> _clean -> insert) on the throwaway Postgres test database and compares the stored
value with the parsed value, column by column.
"""
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select

from src.models import NflverseAsset, NflverseGame, NflverseStage
from src.nflverse import columns as COL
from src.nflverse import load
from src.nflverse.parse import parse_games, stream_rows

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "nflverse"
NOW = datetime(2026, 11, 17, 12, 0, 0)
DIGEST = "c" * 64
DIGEST_2 = "d" * 64
GAME = "2016_01_CAR_DEN"

# The 13 columns added to nflverse_games by the p15_wave_a revision (plan 15-01).
NEW_COLUMNS = (
    "gametime", "kickoff_utc", "spread_line", "home_spread", "total_line", "home_moneyline",
    "away_moneyline", "roof", "surface", "stadium_id", "div_game", "home_rest", "away_rest",
)


def _parsed():
    rows = []
    for row in parse_games(stream_rows(FIX / "games_excerpt.csv", COL.GAMES_COLUMNS)):
        row["_file"] = "games"  # the adapter tags the rows of the mixed `ref` partition
        rows.append(row)
    return rows


def _import(db, rows, digest=DIGEST, force=False):
    begin = load.begin_generation(
        db, "ref", "all", digest=digest, size=10, header_hash="h" * 64, row_total=len(rows),
        release_updated_at="2026-11-01T00:00:00Z", now=NOW, force=force)
    load.stage_chunk(db, "ref", "all", begin.generation, 0, rows)
    return load.finalize_generation(db, "ref", "all", begin.generation, now=NOW)


def test_fixture_has_all_new_columns_parsed():
    by_id = {r["game_id"]: r for r in _parsed()}
    assert set(NEW_COLUMNS) <= set(by_id[GAME])
    assert by_id[GAME]["spread_line"] == -3 and by_id[GAME]["home_spread"] == 3


@pytest.mark.parametrize("column", NEW_COLUMNS)
def test_new_column_lands_in_nflverse_games(lab_db, column):
    # spread_line, home_spread, total_line, gametime, kickoff_utc, home_moneyline, away_moneyline,
    # roof, surface, stadium_id, div_game, home_rest, away_rest: one parametrised case each.
    rows = _parsed()
    _import(lab_db, rows)
    stored = lab_db.get(NflverseGame, GAME)
    expected = next(r for r in rows if r["game_id"] == GAME)[column]
    assert expected is not None, f"fixture row has no value for {column}; the test would prove nothing"
    assert getattr(stored, column) == expected


def test_every_game_row_lands_with_all_new_columns(lab_db):
    rows = _parsed()
    result = _import(lab_db, rows)
    assert result.inserted == len(rows) == lab_db.scalar(select(func.count()).select_from(NflverseGame))
    for row in rows:
        stored = lab_db.get(NflverseGame, row["game_id"])
        for column in NEW_COLUMNS:
            assert getattr(stored, column) == row[column], (row["game_id"], column)


def test_aware_kickoff_survives_json_staging(lab_db):
    # _encode writes isoformat() (offset included) and _decode reads fromisoformat(), so the
    # aware UTC instant must come back identical and still aware.
    begin = load.begin_generation(
        lab_db, "ref", "all", digest=DIGEST, size=10, header_hash="h" * 64, row_total=1,
        release_updated_at="2026-11-01T00:00:00Z", now=NOW)
    kickoff = datetime(2016, 9, 9, 0, 30, tzinfo=timezone.utc)
    load.stage_chunk(lab_db, "ref", "all", begin.generation, 0, [{"game_id": "x", "kickoff_utc": kickoff}])
    (back,) = list(load.read_stage(lab_db, "ref", "all", begin.generation))
    assert back["kickoff_utc"] == kickoff
    assert back["kickoff_utc"].tzinfo is not None
    assert back["kickoff_utc"].utcoffset().total_seconds() == 0


def test_stored_kickoff_is_the_same_instant(lab_db):
    _import(lab_db, _parsed())
    stored = lab_db.get(NflverseGame, GAME).kickoff_utc
    assert stored.tzinfo is not None  # timestamptz comes back aware
    assert stored == datetime(2016, 9, 9, 0, 30, tzinfo=timezone.utc)


def test_observed_weather_is_not_stored(lab_db):
    # The table has no temp/wind column at all (15-01), and the parser never emits them.
    assert not {"temp", "wind"} & {c.name for c in NflverseGame.__table__.columns}
    assert not {"temp", "wind"} & set(_parsed()[0])


def test_ref_reimport_replaces_old_rows_and_is_idempotent(lab_db):
    # A row from an older import that is no longer in the file must disappear (delete-all and
    # re-insert is the `ref` scope), and importing the same file twice must not duplicate rows.
    lab_db.add(NflverseGame(game_id="1999_01_OLD_ROW", season=1999, season_type="REG",
                            spread_line=1.0, home_spread=-1.0))
    lab_db.flush()
    rows = _parsed()
    first = _import(lab_db, rows)
    assert first.deleted == 1 and first.inserted == len(rows)
    assert lab_db.get(NflverseGame, "1999_01_OLD_ROW") is None

    second = _import(lab_db, rows, digest=DIGEST_2, force=True)
    assert second.deleted == len(rows) and second.inserted == len(rows)
    assert lab_db.scalar(select(func.count()).select_from(NflverseGame)) == len(rows)
    assert lab_db.get(NflverseGame, GAME).home_spread == 3
    asset = lab_db.get(NflverseAsset, ("ref", "all"))
    assert asset.state == "active" and asset.row_count == len(rows)
    assert lab_db.scalar(select(func.count()).select_from(NflverseStage)) == 0  # stage drained
