"""NBA slate, lookup, status and season semantics: Eastern dates, DST bounds, postponed games."""
from datetime import date, datetime, timedelta, timezone

import pytest

from src.lab.availability import RESULT_LAG
from src.lab.nba.schedule import (
    eastern_day, game_status, list_slate, lookup_game, season_overview, slate_bounds,
)
from tests.lab._nba_helpers import add_nba_game

NOW = datetime(2026, 1, 20, 12, 0, tzinfo=timezone.utc)


def test_slate_bounds_in_winter_are_five_hours_after_utc_midnight():
    assert slate_bounds(date(2026, 1, 15)) == (datetime(2026, 1, 15, 5, 0), datetime(2026, 1, 16, 5, 0))


def test_slate_bounds_are_23_hours_on_the_spring_forward_day_and_25_on_the_fall_back_day():
    start, end = slate_bounds(date(2026, 3, 8))
    assert end - start == timedelta(hours=23)
    assert (start, end) == (datetime(2026, 3, 8, 5, 0), datetime(2026, 3, 9, 4, 0))
    start, end = slate_bounds(date(2026, 11, 1))
    assert end - start == timedelta(hours=25)
    assert (start, end) == (datetime(2026, 11, 1, 4, 0), datetime(2026, 11, 2, 5, 0))


def test_eastern_day_of_boundary_instants():
    assert eastern_day(datetime(2026, 1, 16, 1, 30)) == date(2026, 1, 15)
    assert eastern_day(datetime(2026, 1, 16, 4, 59)) == date(2026, 1, 15)
    assert eastern_day(datetime(2026, 1, 16, 5, 0)) == date(2026, 1, 16)
    assert eastern_day(datetime(2026, 7, 16, 3, 59)) == date(2026, 7, 15)   # EDT: midnight is 04:00 UTC
    assert eastern_day(datetime(2026, 7, 16, 4, 0)) == date(2026, 7, 16)


def test_a_01_30_utc_tip_belongs_to_the_previous_eastern_date(lab_db):
    add_nba_game(lab_db, "s1", 2026, datetime(2026, 1, 16, 1, 30), "1", "2")
    on_15 = list_slate(lab_db, date(2026, 1, 15), NOW)
    on_16 = list_slate(lab_db, date(2026, 1, 16), NOW)
    assert [g.espn_id for g in on_15] == ["s1"] and on_16 == []


def test_04_59_and_05_00_utc_land_on_different_eastern_dates(lab_db):
    add_nba_game(lab_db, "a", 2026, datetime(2026, 1, 16, 4, 59), "1", "2")
    add_nba_game(lab_db, "b", 2026, datetime(2026, 1, 16, 5, 0), "3", "4")
    assert [g.espn_id for g in list_slate(lab_db, date(2026, 1, 15), NOW)] == ["a"]
    assert [g.espn_id for g in list_slate(lab_db, date(2026, 1, 16), NOW)] == ["b"]


def test_dst_day_games_stay_on_their_own_date(lab_db):
    add_nba_game(lab_db, "d1", 2026, datetime(2026, 3, 8, 4, 59), "1", "2")   # 23:59 ET Mar 7 (still EST)
    add_nba_game(lab_db, "d2", 2026, datetime(2026, 3, 9, 3, 59), "1", "2")   # 23:59 ET Mar 8 (EDT)
    add_nba_game(lab_db, "d3", 2026, datetime(2026, 3, 9, 4, 0), "1", "2")    # 00:00 ET Mar 9
    assert [g.espn_id for g in list_slate(lab_db, date(2026, 3, 7), NOW)] == ["d1"]
    assert [g.espn_id for g in list_slate(lab_db, date(2026, 3, 8), NOW)] == ["d2"]
    assert [g.espn_id for g in list_slate(lab_db, date(2026, 3, 9), NOW)] == ["d3"]


def test_game_status_rules():
    tip = datetime(2026, 1, 20, 0, 0)
    assert game_status("post", True, tip, NOW) == "final"
    assert game_status("in", False, tip, NOW) == "live"
    assert game_status("pre", False, tip, tip.replace(tzinfo=timezone.utc) + timedelta(hours=7)) == "postponed"
    assert game_status("pre", False, tip, tip.replace(tzinfo=timezone.utc) + timedelta(hours=2)) == "scheduled"
    assert game_status("pre", False, tip, tip.replace(tzinfo=timezone.utc) - timedelta(days=3)) == "scheduled"
    assert game_status("pre", False, tip, tip.replace(tzinfo=timezone.utc) + RESULT_LAG) == "scheduled"  # not MORE than the lag
    assert game_status(None, None, None, NOW) == "scheduled"


def test_list_slate_orders_flags_eligibility_and_hides_scores_until_final(lab_db):
    add_nba_game(lab_db, "z", 2026, datetime(2026, 1, 15, 0, 30), "1", "2", 100, 90)           # Jan 14 ET, final
    add_nba_game(lab_db, "y", 2026, datetime(2026, 1, 15, 0, 30), "3", "4", 80, 85)            # same tip, id order
    add_nba_game(lab_db, "p", 2026, datetime(2026, 1, 15, 2, 0), "5", "6", 3, 4, season_type=3)  # playoff
    add_nba_game(lab_db, "x", 2026, datetime(2026, 1, 15, 3, 0), "7", "8", 30, 20, state="in", completed=False)
    add_nba_game(lab_db, "pre", 2026, datetime(2026, 1, 15, 4, 0), "9", "10", season_type=1)    # preseason: excluded
    slate = list_slate(lab_db, date(2026, 1, 14), NOW)
    assert [g.espn_id for g in slate] == ["y", "z", "p", "x"]
    by = {g.espn_id: g for g in slate}
    assert by["z"].status == "final" and (by["z"].home_score, by["z"].away_score) == (100, 90)
    assert by["x"].status == "live" and by["x"].home_score is None  # live scores come from the scoreboard, not here
    assert by["z"].model_eligible and by["y"].model_eligible
    assert by["p"].model_eligible is False and by["p"].season_type == 3
    assert by["z"].tip_utc == "2026-01-15T00:30:00Z"
    assert by["z"].home_abbr == "T1" and by["z"].away_abbr == "T2"


def test_a_past_game_a_future_game_and_an_empty_day(lab_db):
    add_nba_game(lab_db, "old", 2026, datetime(2025, 12, 1, 1, 0), "1", "2", 100, 90)
    add_nba_game(lab_db, "new", 2026, datetime(2026, 2, 1, 1, 0), "1", "2")
    assert list_slate(lab_db, date(2026, 1, 1), NOW) == []
    assert list_slate(lab_db, date(2026, 1, 31), NOW)[0].status == "scheduled"
    assert list_slate(lab_db, date(2025, 11, 30), NOW)[0].status == "final"


def test_a_stale_not_completed_game_is_postponed_not_final_or_live(lab_db):
    add_nba_game(lab_db, "late", 2026, datetime(2026, 1, 19, 0, 0), "1", "2", state="pre", completed=False)
    now = datetime(2026, 1, 19, 7, 0, tzinfo=timezone.utc)      # 7 hours after tip-off
    assert list_slate(lab_db, date(2026, 1, 18), now)[0].status == "postponed"
    soon = datetime(2026, 1, 19, 2, 0, tzinfo=timezone.utc)     # 2 hours after tip-off
    assert list_slate(lab_db, date(2026, 1, 18), soon)[0].status == "scheduled"


def test_lookup_game_returns_identity_and_none_for_unknown_or_other_sport(lab_db):
    add_nba_game(lab_db, "L1", 2026, datetime(2026, 1, 16, 1, 30), "1", "2", 100, 90)
    add_nba_game(lab_db, "L2", 2026, datetime(2026, 1, 16, 1, 30), "1", "2", 100, 90, sport="nfl")
    info = lookup_game(lab_db, "L1", NOW)
    assert (info.espn_id, info.season, info.eastern_date, info.status) == ("L1", 2026, date(2026, 1, 15), "final")
    assert lookup_game(lab_db, "nope", NOW) is None
    assert lookup_game(lab_db, "L2", NOW) is None   # same id string, but an NFL row


def test_season_overview_counts_regular_season_and_picks_a_default_date(lab_db):
    add_nba_game(lab_db, "o1", 2026, datetime(2025, 11, 1, 23, 0), "1", "2", 100, 90)
    add_nba_game(lab_db, "o2", 2026, datetime(2026, 1, 25, 1, 0), "1", "2")           # Jan 24 ET
    add_nba_game(lab_db, "o3", 2026, datetime(2026, 1, 25, 23, 0), "1", "2")          # Jan 25 ET
    add_nba_game(lab_db, "o4", 2026, datetime(2026, 4, 20, 23, 0), "1", "2", season_type=3)
    add_nba_game(lab_db, "o5", 2025, datetime(2024, 11, 5, 1, 0), "1", "2", 100, 90)
    overview = season_overview(lab_db, NOW)
    seasons = {s["season"]: s for s in overview["seasons"]}
    assert seasons[2026]["n_games"] == 3 and seasons[2026]["first_date"] == date(2025, 11, 1)
    assert seasons[2026]["last_date"] == date(2026, 1, 25)
    assert seasons[2025]["n_games"] == 1
    assert overview["default"] == {"season": 2026, "date": date(2026, 1, 24)}  # first game day on or after today


def test_season_overview_falls_back_to_the_last_date_and_to_none(lab_db):
    assert season_overview(lab_db, NOW) == {"seasons": [], "default": None}
    add_nba_game(lab_db, "q1", 2026, datetime(2025, 12, 1, 1, 0), "1", "2", 100, 90)
    add_nba_game(lab_db, "q2", 2026, datetime(2025, 12, 5, 1, 0), "1", "2", 100, 90)
    assert season_overview(lab_db, NOW)["default"] == {"season": 2026, "date": date(2025, 12, 4)}


def test_slate_query_is_not_injectable(lab_db):
    add_nba_game(lab_db, "i1", 2026, datetime(2026, 1, 16, 1, 30), "1", "2")
    assert lookup_game(lab_db, "i1' OR '1'='1", NOW) is None
    with pytest.raises(TypeError):
        list_slate(lab_db, "2026-01-15' OR 1=1 --", NOW)
