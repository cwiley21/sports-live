"""Schedule context (rest, travel, time zone, streaks) is derived from stored games only (D-04)."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from src.lab.pregame.build import build_pregame_features
from src.lab.venues import get_venue, haversine_miles
from tests.lab._league import kickoff_for
from tests.lab._pregame_helpers import add_game

KEYS = ["rest_diff", "div_game", "travel_miles_away", "tz_shift_away_hours", "home_streak_home",
        "away_streak_road"]


def play(db, gid, season, week, home, away, stadium=None, kickoff=None, gameday=None, done=True, **kw):
    return add_game(db, gid, season, week, home, away, kickoff, stadium_id=stadium, gameday=gameday,
                    home_score=24 if done else None, away_score=17 if done else None, **kw)


def build_one(db, gid, keys=KEYS):
    db.commit()
    features, prov = build_pregame_features(db, game_ids=[gid], feature_keys=keys)
    return features.loc[gid], prov.loc[gid]


def test_rest_across_a_bye_is_fourteen_days(lab_db):
    play(lab_db, "g1", 2024, 1, "AAA", "XXX")            # AAA's last game, then a bye
    play(lab_db, "g2a", 2024, 1, "BBB", "YYY")
    play(lab_db, "g2b", 2024, 2, "BBB", "YYY")           # BBB played the following Sunday
    gid = "2024_03_AAA_BBB"
    play(lab_db, gid, 2024, 3, "BBB", "AAA", done=False)
    row, prov = build_one(lab_db, gid, ["rest_diff"])
    assert row["rest_diff"] == 7 - 14                    # home BBB rested 7 days, away AAA 14
    assert prov["rest_diff"] == pd.Timestamp(kickoff_for(2024, 2))  # latest of the two previous kickoffs


def test_thursday_after_sunday_is_a_four_day_week(lab_db):
    sunday = kickoff_for(2024, 2)
    monday_night = sunday + timedelta(days=1, hours=3)
    play(lab_db, "h_prev", 2024, 2, "HHH", "XXX", kickoff=sunday)
    play(lab_db, "a_prev", 2024, 2, "XXY", "AAA", kickoff=monday_night,
         gameday=(sunday + timedelta(days=1)).replace(tzinfo=None, hour=0))
    thursday = sunday + timedelta(days=4, hours=7, minutes=15)  # 00:15 UTC Friday = Thursday night local
    gid = "2024_03_AAA_HHH"
    play(lab_db, gid, 2024, 3, "HHH", "AAA", kickoff=thursday,
         gameday=(sunday + timedelta(days=4)).replace(tzinfo=None, hour=0), done=False)
    row, _ = build_one(lab_db, gid, ["rest_diff"])
    assert row["rest_diff"] == 4 - 3                     # Sunday to Thursday vs Monday to Thursday


def test_travel_miles_and_time_zone_shift_from_the_previous_venue(lab_db):
    play(lab_db, "away_prev", 2024, 1, "AAA", "XXX", stadium="SEA00")   # AAA's previous game, in Seattle
    play(lab_db, "home_prev", 2024, 1, "BBB", "YYY", stadium="NYC01")
    gid = "2024_02_AAA_BBB"
    play(lab_db, gid, 2024, 2, "BBB", "AAA", stadium="NYC01", done=False)
    row, prov = build_one(lab_db, gid, ["travel_miles_away", "tz_shift_away_hours"])
    sea, nyc = get_venue("SEA00"), get_venue("NYC01")
    assert row["travel_miles_away"] == pytest.approx(haversine_miles(sea.lat, sea.lon, nyc.lat, nyc.lon))
    assert row["travel_miles_away"] == pytest.approx(2410, rel=0.03)  # Seattle to the Meadowlands, about 2,400 mi
    assert row["tz_shift_away_hours"] == 3.0             # Pacific to Eastern
    assert prov["travel_miles_away"] == pd.Timestamp(kickoff_for(2024, 1))


def test_unknown_venue_gives_nan_not_a_guess(lab_db):
    play(lab_db, "away_prev", 2024, 1, "AAA", "XXX", stadium="NOWHERE")
    play(lab_db, "home_prev", 2024, 1, "BBB", "YYY", stadium="NYC01")
    gid = "2024_02_AAA_BBB"
    play(lab_db, gid, 2024, 2, "BBB", "AAA", stadium="NYC01", done=False)
    row, _ = build_one(lab_db, gid, ["travel_miles_away", "tz_shift_away_hours"])
    assert pd.isna(row["travel_miles_away"]) and pd.isna(row["tz_shift_away_hours"])


def test_home_and_road_streaks_count_consecutive_games_within_the_season(lab_db):
    for week in (1, 2):
        play(lab_db, f"b{week}", 2024, week, "BBB", f"B{week}X")        # BBB: home, home
    play(lab_db, "c1", 2024, 1, "C1X", "CCC")                         # CCC: road, road, home, road, road
    play(lab_db, "c2", 2024, 2, "C2X", "CCC")
    play(lab_db, "c3", 2024, 3, "CCC", "C3X")
    play(lab_db, "c4", 2024, 4, "C4X", "CCC")
    play(lab_db, "c5", 2024, 5, "C5X", "CCC")
    play(lab_db, "b_prev_season", 2023, 17, "BBB", "OLD")             # earlier season never counts
    g_home = "2024_03_DDD_BBB"
    g_away = "2024_06_CCC_DDD"
    play(lab_db, g_home, 2024, 3, "BBB", "DDD", done=False)
    play(lab_db, g_away, 2024, 6, "DDD", "CCC", done=False)
    lab_db.commit()
    db_features, _ = build_pregame_features(
        lab_db, game_ids=[g_home, g_away], feature_keys=["home_streak_home", "away_streak_road"])
    assert db_features.loc[g_home, "home_streak_home"] == 2        # BBB's two preceding games were at home
    assert db_features.loc[g_away, "away_streak_road"] == 2        # CCC's last two were on the road (after c3 at home)


def test_first_game_of_a_season_uses_the_previous_seasons_last_venue(lab_db):
    play(lab_db, "2023_18_AAA", 2023, 18, "AAA", "XXX", stadium="SEA00")
    play(lab_db, "bbb_prev", 2023, 18, "BBB", "YYY", stadium="NYC01")
    gid = "2024_01_AAA_BBB"
    play(lab_db, gid, 2024, 1, "BBB", "AAA", stadium="NYC01", done=False)
    row, _ = build_one(lab_db, gid, ["travel_miles_away", "rest_diff", "home_streak_home", "away_streak_road"])
    assert row["travel_miles_away"] == pytest.approx(2410, rel=0.03)
    assert row["rest_diff"] == 0                          # both teams' previous games are in an earlier season: 7 and 7
    assert row["home_streak_home"] == 0 and row["away_streak_road"] == 0


def test_div_game_passes_through(lab_db):
    play(lab_db, "d1", 2024, 1, "AAA", "BBB", div_game=1, done=False)
    play(lab_db, "d2", 2024, 2, "AAA", "CCC", div_game=0, done=False)
    lab_db.commit()
    features, _ = build_pregame_features(lab_db, game_ids=["d1", "d2"], feature_keys=["div_game"])
    assert features.loc["d1", "div_game"] == 1 and features.loc["d2", "div_game"] == 0


def test_only_games_before_as_of_are_used(lab_db):
    # a completed game that kicks off 30 minutes before the target is inside the 60-minute lead: ignored
    target_kick = kickoff_for(2024, 2)
    play(lab_db, "early", 2024, 1, "AAA", "XXX", stadium="SEA00")
    play(lab_db, "late", 2024, 2, "AAA", "YYY", stadium="DEN00", kickoff=target_kick - timedelta(minutes=30))
    gid = "2024_02_AAA_ZZZ"
    play(lab_db, gid, 2024, 2, "ZZZ", "AAA", stadium="NYC01", done=False)
    _, prov = build_one(lab_db, gid, ["travel_miles_away"])
    assert prov["travel_miles_away"] == pd.Timestamp(kickoff_for(2024, 1))   # not the 30-minutes-earlier game


def test_derived_rest_vs_schedule_file_rest_is_informational(lab_db, record_property):
    # research assumption A8: how often does the schedule file's home_rest/away_rest agree with the rest we derive?
    play(lab_db, "p1", 2024, 1, "AAA", "XXX")
    play(lab_db, "p2", 2024, 1, "BBB", "YYY")
    play(lab_db, "p3", 2024, 1, "CCC", "ZZY")
    play(lab_db, "p4", 2024, 1, "DDD", "WWY")
    play(lab_db, "t_agree", 2024, 2, "AAA", "BBB", home_rest=7, away_rest=7, done=False)
    play(lab_db, "t_differs", 2024, 2, "CCC", "DDD", home_rest=9, away_rest=7, done=False)
    play(lab_db, "t_missing", 2024, 2, "EEE", "FFF", done=False)
    lab_db.commit()
    ids = ["t_agree", "t_differs", "t_missing"]
    features, _ = build_pregame_features(lab_db, game_ids=ids, feature_keys=["rest_diff"])
    schedule = {"t_agree": 7 - 7, "t_differs": 9 - 7}
    compared = [g for g in ids if g in schedule and not pd.isna(features.loc[g, "rest_diff"])]
    agree = sum(1 for g in compared if features.loc[g, "rest_diff"] == schedule[g])
    rate = agree / len(compared)
    record_property("derived_rest_agreement_rate", rate)
    print(f"\nA8 informational: derived rest_diff agrees with schedule home_rest-away_rest on "
          f"{agree}/{len(compared)} games ({rate:.0%})")
    assert len(compared) == 2 and 0.0 <= rate <= 1.0
