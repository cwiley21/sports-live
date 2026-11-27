import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.data.standings import detect_phase

FIX = Path(__file__).parent / "fixtures" / "standings"


def seasons(name):
    return json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))["seasons"]


def at(*a):
    return datetime(*a, tzinfo=timezone.utc)


def test_mlb_offseason_final():
    assert detect_phase("mlb", seasons("mlb_standings"), at(2026, 11, 27)) == ("offseason", 2026, "2026 final")


def test_mlb_postseason_and_in_season():
    s = seasons("mlb_standings")
    assert detect_phase("mlb", s, at(2026, 10, 15)) == ("postseason", 2026, "2026 playoffs")
    assert detect_phase("mlb", s, at(2026, 6, 1)) == ("in_season", 2026, "2026 season")


def test_mlb_spring_training_falls_back_to_last_final():
    # Pre window: default feed flips to empty groups, so the label stays on the last final season.
    assert detect_phase("mlb", seasons("mlb_standings"), at(2026, 3, 1)) == ("offseason", 2025, "2025 final")


def test_nba_end_year_and_labels():
    s = seasons("nba_standings")
    assert detect_phase("nba", s, at(2026, 8, 1)) == ("offseason", 2026, "2025-26 final")
    assert detect_phase("nba", s, at(2026, 12, 1)) == ("in_season", 2027, "2026-27 season")
    assert detect_phase("nba", s, at(2027, 4, 14)) == ("postseason", 2027, "2026-27 playoffs")  # play-in
    assert detect_phase("nba", s, at(2027, 5, 1)) == ("postseason", 2027, "2026-27 playoffs")


def test_nfl_labels():
    s = seasons("nfl_standings")
    assert detect_phase("nfl", s, at(2026, 9, 20)) == ("in_season", 2026, "2026 season")
    assert detect_phase("nfl", s, at(2026, 1, 20)) == ("postseason", 2025, "2025 playoffs")
    assert detect_phase("nfl", s, at(2026, 4, 1)) == ("offseason", 2025, "2025 final")


@pytest.mark.parametrize("bad", [None, [], [{"year": "x"}], "no"])
def test_bad_seasons_raise(bad):
    with pytest.raises(ValueError):
        detect_phase("nfl", bad, at(2026, 1, 1))
