"""Sign convention and kickoff-instant tests for the nflverse schedule parser (R-08, Pitfalls 1, 2, 12).

nflverse `spread_line` is positive when the HOME team is favored. This app stores the home-side
handicap, which is negative when home is favored, so `home_spread == -spread_line`. The flip happens
exactly once, inside parse_games.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.nflverse import columns as COL
from src.nflverse.parse import HeaderDrift, parse_games, stream_rows

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "nflverse"


def _fixture_games() -> dict:
    rows = parse_games(stream_rows(FIX / "games_excerpt.csv", COL.GAMES_COLUMNS))
    return {g["game_id"]: g for g in rows}


def _blank_row(**over) -> dict:
    """The `base = {c: None ...}` pattern from tests/test_nflverse_parse.py."""
    base = {c: None for c in COL.GAMES_COLUMNS}
    base.update(game_id="g", season="2025", game_type="REG", week="1",
                home_team="PHI", away_team="DAL")
    base.update(over)
    return base


def test_away_favored_row_flips_to_positive_home_spread():
    # 2016 CAR at DEN: nflverse spread_line -3 means the AWAY team (CAR) is favored by 3,
    # so Denver, the home team, is the underdog getting +3.
    g = _fixture_games()["2016_01_CAR_DEN"]
    assert g["spread_line"] == -3
    assert g["home_spread"] == 3
    assert g["home_moneyline"] == 136 and g["away_moneyline"] == -150  # underdog is positive


def test_home_favored_row_flips_to_negative_home_spread():
    g = _fixture_games()["2025_01_DAL_PHI"]
    assert g["spread_line"] == 8.5
    assert g["home_spread"] == -8.5
    assert g["home_moneyline"] == -425 and g["away_moneyline"] == 330  # favorite is negative


def test_missing_spread_stays_none_not_zero():
    g = list(parse_games([_blank_row()]))[0]
    assert g["spread_line"] is None and g["home_spread"] is None


def test_pick_em_zero_spread_has_no_negative_zero():
    g = list(parse_games([_blank_row(spread_line="0")]))[0]
    assert g["spread_line"] == 0 and g["home_spread"] == 0


def test_kickoff_is_eastern_converted_to_utc_in_summer():
    # 2016-09-08 20:30 Eastern (EDT, UTC-4) is 2016-09-09 00:30 UTC: the date rolls over.
    g = _fixture_games()["2016_01_CAR_DEN"]
    assert g["gametime"] == "20:30"
    assert g["kickoff_utc"] == datetime(2016, 9, 9, 0, 30, tzinfo=timezone.utc)
    assert g["kickoff_utc"].utcoffset() == timedelta(0)  # aware, UTC


def test_kickoff_uses_standard_time_in_january():
    # 13:00 Eastern in January is EST (UTC-5), so 18:00 UTC, not 17:00.
    row = _blank_row(gameday="2025-01-12", gametime="13:00")
    g = list(parse_games([row]))[0]
    assert g["kickoff_utc"] == datetime(2025, 1, 12, 18, 0, tzinfo=timezone.utc)


def test_kickoff_dst_boundary_weeks_differ_by_one_hour():
    # US daylight saving time ended on 2025-11-02: 13:00 Eastern is 17:00 UTC (EDT) on Oct 26
    # and 18:00 UTC (EST) on Nov 9.
    before = list(parse_games([_blank_row(gameday="2025-10-26", gametime="13:00")]))[0]
    after = list(parse_games([_blank_row(gameday="2025-11-09", gametime="13:00")]))[0]
    assert before["kickoff_utc"].hour == 17
    assert after["kickoff_utc"].hour == 18


@pytest.mark.parametrize("gameday,gametime", [
    ("2025-09-07", None),       # nflverse leaves gametime empty for some future rows
    ("2025-09-07", ""),
    ("2025-09-07", "TBD"),      # malformed
    ("2025-09-07", "25:99"),    # out of range
    (None, "13:00"),
])
def test_missing_or_malformed_time_yields_no_kickoff(gameday, gametime):
    g = list(parse_games([_blank_row(gameday=gameday, gametime=gametime)]))[0]
    assert g["kickoff_utc"] is None


def test_observed_weather_and_outcome_keys_never_parsed():
    rows = list(parse_games(stream_rows(FIX / "games_excerpt.csv", COL.GAMES_COLUMNS)))
    assert rows
    forbidden = {"temp", "wind", "result", "home_qb_id", "away_qb_id", "referee",
                 "home_coach", "away_coach"}
    for g in rows:
        assert not forbidden & set(g)
    assert not forbidden & set(COL.GAMES_COLUMNS)


def test_all_new_keys_are_emitted():
    g = _fixture_games()["2016_01_CAR_DEN"]
    for key in ("gametime", "kickoff_utc", "spread_line", "home_spread", "total_line",
                "home_moneyline", "away_moneyline", "roof", "surface", "stadium_id",
                "div_game", "home_rest", "away_rest"):
        assert key in g, key
    assert (g["roof"], g["surface"], g["stadium_id"]) == ("outdoors", "grass", "DEN00")
    assert g["total_line"] == 40.5 and g["div_game"] == 0
    assert g["home_rest"] == 7 and g["away_rest"] == 7


def test_missing_new_column_raises_header_drift(tmp_path):
    p = tmp_path / "games.csv"
    cols = [c for c in COL.GAMES_COLUMNS if c != "spread_line"]
    p.write_text(",".join(cols) + "\n", encoding="utf-8")
    with pytest.raises(HeaderDrift):
        list(stream_rows(p, COL.GAMES_COLUMNS))
