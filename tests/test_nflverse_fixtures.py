"""Sanity checks for the recorded nflverse fixture excerpts."""

import csv
import gzip
import io
from pathlib import Path

FIX = Path(__file__).parent / "fixtures" / "nflverse"
FILES = [
    "pbp_2025_excerpt.csv.gz",
    "pbp_2016_excerpt.csv.gz",
    "stats_player_week_2025_excerpt.csv",
    "stats_player_reg_2025_excerpt.csv",
    "ngs_passing_excerpt.csv",
    "ngs_receiving_excerpt.csv",
    "ngs_rushing_excerpt.csv",
    "ftn_charting_2025_excerpt.csv",
    "pbp_participation_2025_excerpt.csv",
    "players_excerpt.csv",
    "games_excerpt.csv",
]


def _rows(name: str) -> list[dict]:
    raw = (FIX / name).read_bytes()
    if name.endswith(".gz"):
        raw = gzip.decompress(raw)
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"), newline="")))


def test_all_files_exist_and_small():
    for name in FILES + ["NOTICE.md", "record_fixtures.py"]:
        path = FIX / name
        assert path.exists(), name
        assert path.stat().st_size < 3_000_000, name


def test_pbp_2025_excerpt_shape():
    rows = _rows("pbp_2025_excerpt.csv.gz")
    assert len({r["game_id"] for r in rows}) == 2
    needed = {"epa", "qb_epa", "success", "cpoe", "air_yards", "passer_player_id",
              "rusher_player_id", "receiver_player_id"}
    assert needed <= set(rows[0])
    assert len(rows[0]) == 372
    assert any(r["qb_scramble"] == "1" for r in rows)
    assert any(r["sack"] == "1" for r in rows)
    assert any(r["fumble_lost"] == "1" and r["receiver_player_id"] for r in rows)


def test_pbp_2016_is_single_game():
    assert len({r["game_id"] for r in _rows("pbp_2016_excerpt.csv.gz")}) == 1


def test_ftn_excerpt_is_tiny_with_blitz():
    rows = _rows("ftn_charting_2025_excerpt.csv")
    assert 1 <= len(rows) <= 60
    assert any(r["n_blitzers"] not in ("", "0") for r in rows)


def test_participation_excerpt_shape():
    rows = _rows("pbp_participation_2025_excerpt.csv")
    assert list(rows[0]) == ["nflverse_game_id", "play_id", "route", "was_pressure", "defense_coverage_type",
                             "number_of_pass_rushers", "defense_man_zone_type"]
    assert any(r["number_of_pass_rushers"] != "" for r in rows)
    assert any(r["defense_man_zone_type"] == "MAN_COVERAGE" for r in rows)
    assert any(r["defense_man_zone_type"] == "ZONE_COVERAGE" for r in rows)
    assert 1 <= len(rows) <= 80
    pbp = {(r["game_id"], r["play_id"]) for r in _rows("pbp_2025_excerpt.csv.gz")}
    assert sum((r["nflverse_game_id"], r["play_id"]) in pbp for r in rows) >= 20
    assert any(r["route"] == "" for r in rows)
    assert any(r["was_pressure"] == "" for r in rows)


def test_notice_names_licences_and_files():
    text = (FIX / "NOTICE.md").read_text(encoding="utf-8")
    assert "FTN Data via nflverse" in text
    assert "CC BY-SA 4.0" in text
    for name in FILES:
        assert name in text, name


def test_ryoe_null_for_2016():
    rows = [r for r in _rows("ngs_rushing_excerpt.csv") if r["season"] == "2016"]
    assert rows
    assert all(r["rush_yards_over_expected_per_att"] == "" for r in rows)
