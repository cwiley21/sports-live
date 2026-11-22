"""Rolling EPA features use prior completed games only (R-07, T-15-29), ordered by kickoff_utc."""
from datetime import timedelta

import pandas as pd
import pytest
from sqlalchemy import update

from src.lab.pregame import build, nfl
from src.lab.pregame.build import build_pregame_features
from src.models import NflverseGame
from tests.lab._league import kickoff_for
from tests.lab._pregame_helpers import add_game, add_stats

KEYS = ["roll_off_epa_l5_diff", "roll_def_epa_l5_diff"]
# AAA offense, weeks 1-6 of 2024: uneven play counts so plays-weighting differs from a mean of ratios
N = [10, 50, 20, 40, 30, 60]
S = [1.0, 10.0, 4.0, 8.0, 3.0, 12.0]


def history(db, team, season=2024, weeks=range(1, 7), n=N, s=S, def_ratio=0.5, alias=None):
    """`team` plays at home each week against a one-off opponent; stats are stored for `team` only."""
    for k, week in enumerate(weeks):
        gid = f"{season}_{week:02d}_{team[0]}{week}X_{team}"
        add_game(db, gid, season, week, team, f"{team[0]}{week}X", home_score=24, away_score=17)
        add_stats(db, gid, alias or team, f"{team[0]}{week}X", season, week,
                  off=(s[k], n[k]), deff=(def_ratio * n[k], n[k]))


def zz_history(db):
    history(db, "ZZZ", s=[0.0] * 6, def_ratio=0.1)


def target(db, home="AAA", away="ZZZ", week=7, season=2024):
    gid = f"{season}_{week:02d}_{away}_{home}"
    add_game(db, gid, season, week, home, away)
    return gid


def build_one(db, gid, keys=KEYS):
    db.commit()
    features, prov = build_pregame_features(db, game_ids=[gid], feature_keys=keys)
    return features.loc[gid], prov.loc[gid]


def test_plays_weighted_mean_over_the_last_five_games(lab_db):
    history(lab_db, "AAA", def_ratio=0.5)
    zz_history(lab_db)
    gid = target(lab_db)
    row, prov = build_one(lab_db, gid)
    # last five of six games (weeks 2-6): 37 EPA over 200 plays, not the 0.18 mean of the five ratios
    assert row["roll_off_epa_l5_diff"] == pytest.approx(37.0 / 200.0)
    assert row["roll_off_epa_l5_diff"] != pytest.approx(0.18)
    assert row["roll_def_epa_l5_diff"] == pytest.approx(0.5 - 0.1)
    assert prov["roll_off_epa_l5_diff"] == pd.Timestamp(kickoff_for(2024, 6))


def test_target_games_own_stats_never_change_its_rolling_features(lab_db):
    history(lab_db, "AAA")
    zz_history(lab_db)
    gid = target(lab_db)
    before, _ = build_one(lab_db, gid)

    # the target now has a result and garbage EPA rows: they must not move its own features
    lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == gid).values(home_score=99, away_score=0))
    add_stats(lab_db, gid, "AAA", "ZZZ", 2024, 7, off=(5000.0, 40), deff=(-5000.0, 40))
    add_stats(lab_db, gid, "ZZZ", "AAA", 2024, 7, off=(-5000.0, 40), deff=(5000.0, 40))
    after, _ = build_one(lab_db, gid)
    pd.testing.assert_series_equal(before, after)


def test_first_games_are_nan_until_three_prior_games_exist(lab_db):
    # AAA (home) meets ZZZ every week of 2024; both teams carry the same stats history
    for k, week in enumerate(range(1, 7)):
        gid = f"2024_{week:02d}_ZZZ_AAA"
        add_game(lab_db, gid, 2024, week, "AAA", "ZZZ", home_score=24, away_score=17)
        add_stats(lab_db, gid, "AAA", "ZZZ", 2024, week, off=(S[k], N[k]), deff=(0.5 * N[k], N[k]))
        add_stats(lab_db, gid, "ZZZ", "AAA", 2024, week, off=(0.0, N[k]), deff=(0.1 * N[k], N[k]))
    lab_db.commit()
    ids = [f"2024_{w:02d}_ZZZ_AAA" for w in range(1, 7)]
    features, prov = build_pregame_features(lab_db, game_ids=ids, feature_keys=KEYS)
    assert features.loc[ids[:3], KEYS].isna().all().all()  # 0, 1 and 2 prior games: not enough
    assert prov.loc[ids[:3]].isna().all().all()
    # week 4 sees weeks 1-3 (three games): 15 EPA over 80 plays for AAA, zero for ZZZ
    assert features.loc[ids[3], "roll_off_epa_l5_diff"] == pytest.approx(15.0 / 80.0)
    assert features.loc[ids[3], "roll_def_epa_l5_diff"] == pytest.approx(0.4)
    assert prov.loc[ids[3], "roll_off_epa_l5_diff"] == pd.Timestamp(kickoff_for(2024, 3))


def test_window_carries_across_a_season_boundary(lab_db):
    history(lab_db, "AAA", season=2023, weeks=[16, 17], n=[20, 30], s=[2.0, 6.0])
    history(lab_db, "AAA", season=2024, weeks=[1], n=[50], s=[5.0])
    history(lab_db, "ZZZ", season=2023, weeks=[16, 17], n=[20, 30], s=[0.0, 0.0], def_ratio=0.0)
    history(lab_db, "ZZZ", season=2024, weeks=[1], n=[50], s=[0.0], def_ratio=0.0)
    gid = target(lab_db, week=2)
    row, prov = build_one(lab_db, gid, ["roll_off_epa_l5_diff"])
    assert row["roll_off_epa_l5_diff"] == pytest.approx((2.0 + 6.0 + 5.0) / (20 + 30 + 50))
    assert prov["roll_off_epa_l5_diff"] == pd.Timestamp(kickoff_for(2024, 1))


def test_team_code_aliases_meet_through_the_shared_normaliser(lab_db):
    # games say LAR / WSH; the team-game rows were written with the nflverse variants LA / WAS
    history(lab_db, "LAR", alias="LA")
    history(lab_db, "WSH", alias="WAS", s=[0.0] * 6, def_ratio=0.1)
    gid = target(lab_db, home="LAR", away="WSH")
    row, _ = build_one(lab_db, gid)
    assert row["roll_off_epa_l5_diff"] == pytest.approx(37.0 / 200.0)
    assert nfl.canon_team("LA") == nfl.canon_team("LAR") == "LAR"
    assert nfl.canon_team("WAS") == nfl.canon_team("WSH") == "WSH"
    assert nfl.canon_team("OAK") == "LV" and nfl.canon_team("SD") == "LAC"


def test_alias_in_the_games_table_also_matches(lab_db):
    # the opposite drift: games say LA, the team-game rows say LAR
    history(lab_db, "LA", alias="LAR")
    history(lab_db, "WAS", alias="WSH", s=[0.0] * 6, def_ratio=0.1)
    gid = target(lab_db, home="LA", away="WAS")
    row, _ = build_one(lab_db, gid)
    assert row["roll_off_epa_l5_diff"] == pytest.approx(37.0 / 200.0)


def test_ordering_is_by_kickoff_not_by_game_date(lab_db):
    # weeks 1, 2 and 4 are ordinary. P is nominally week 5 with a LATE gameday, but its kickoff was before the
    # target's as_of, so it counts. Q is nominally week 3 with an EARLY gameday, but kicked off after as_of.
    history(lab_db, "AAA", weeks=[1, 2, 4], n=[10, 50, 40], s=[1.0, 10.0, 8.0])
    history(lab_db, "ZZZ", weeks=[1, 2, 4], n=[10, 50, 40], s=[0.0, 0.0, 0.0], def_ratio=0.0)
    week6 = kickoff_for(2024, 6)
    p_kick = week6 - timedelta(days=3)  # the Thursday before the target
    late_day = (week6 + timedelta(days=9)).replace(tzinfo=None, hour=0)
    add_game(lab_db, "2024_05_P_AAA", 2024, 5, "AAA", "P5X", p_kick, home_score=20, away_score=10, gameday=late_day)
    add_stats(lab_db, "2024_05_P_AAA", "AAA", "P5X", 2024, 5, off=(6.0, 30), deff=(0.0, 30))
    q_kick = week6 + timedelta(days=1)  # after the target's as_of
    early_day = kickoff_for(2024, 3).replace(tzinfo=None, hour=0)
    add_game(lab_db, "2024_03_Q_AAA", 2024, 3, "AAA", "Q3X", q_kick, home_score=20, away_score=10, gameday=early_day)
    add_stats(lab_db, "2024_03_Q_AAA", "AAA", "Q3X", 2024, 3, off=(9000.0, 20), deff=(0.0, 20))
    gid = target(lab_db, week=6)
    row, prov = build_one(lab_db, gid, ["roll_off_epa_l5_diff"])
    # included: weeks 1, 2, 4 and P; excluded: Q (9000 EPA would dominate if it leaked)
    assert row["roll_off_epa_l5_diff"] == pytest.approx((1.0 + 10.0 + 8.0 + 6.0) / (10 + 50 + 40 + 30))
    assert prov["roll_off_epa_l5_diff"] == pd.Timestamp(p_kick)


def test_a_target_with_no_team_game_row_still_gets_rolling_values(lab_db):
    history(lab_db, "AAA")
    zz_history(lab_db)
    gid = target(lab_db)  # unplayed: null scores, no team-game rows (the live writer's case)
    row, _ = build_one(lab_db, gid)
    assert row["roll_off_epa_l5_diff"] == pytest.approx(37.0 / 200.0)


def test_an_incomplete_earlier_game_does_not_take_a_slot_in_the_window(lab_db):
    history(lab_db, "AAA")
    zz_history(lab_db)
    # cancelled game: no scores, no stats, kicked off between week 6 and the target
    add_game(lab_db, "2024_06_C_AAA", 2024, 6, "AAA", "C6X", kickoff_for(2024, 6) + timedelta(hours=2))
    gid = target(lab_db, week=8)
    row, _ = build_one(lab_db, gid, ["roll_off_epa_l5_diff"])
    assert row["roll_off_epa_l5_diff"] == pytest.approx(37.0 / 200.0)


def test_asof_window_equals_a_groupby_shift_rolling(lab_db):
    # the as-of join is the same thing as shift(1).rolling(5, min_periods=3) on the team's completed games,
    # read at an extra NaN row that stands for the not-yet-played target
    history(lab_db, "AAA")
    zz_history(lab_db)
    gid = target(lab_db)
    row, _ = build_one(lab_db, gid, ["roll_off_epa_l5_diff"])
    extended = pd.DataFrame({"s": S + [float("nan")], "n": N + [float("nan")]})
    shifted = extended.shift(1).rolling(5, min_periods=3).sum()
    assert row["roll_off_epa_l5_diff"] == pytest.approx((shifted["s"] / shifted["n"]).iloc[6])


def test_no_open_transaction_when_the_first_pandas_computation_starts(lab_db, monkeypatch):
    history(lab_db, "AAA")
    zz_history(lab_db)
    gid = target(lab_db)
    lab_db.commit()
    seen = []

    def spy(name):
        real = getattr(nfl, name)

        def wrapper(*args, **kwargs):
            seen.append((name, lab_db.in_transaction()))
            return real(*args, **kwargs)
        return wrapper

    for name in ("elo_family", "ratings_family", "rolling_family", "schedule_family", "weather_family",
                 "market_family"):
        monkeypatch.setattr(build.nfl, name, spy(name))
    build_pregame_features(lab_db, game_ids=[gid], include_market=True,
                           feature_keys=["elo_diff", "roll_off_epa_l5_diff", "rest_diff", "wx_indoor",
                                         "opening_home_no_vig"])
    assert [n for n, _ in seen] == ["elo_family", "rolling_family", "schedule_family", "weather_family",
                                   "market_family"]
    assert all(open_ is False for _, open_ in seen)


def test_unknown_key_market_without_flag_unknown_game_and_missing_kickoff_raise(lab_db):
    history(lab_db, "AAA")
    gid = target(lab_db)
    add_game(lab_db, "2024_09_NOKO_AAA", 2024, 9, "AAA", "NOKO")
    lab_db.commit()
    lab_db.execute(update(NflverseGame).where(NflverseGame.game_id == "2024_09_NOKO_AAA").values(kickoff_utc=None))
    lab_db.commit()
    with pytest.raises(ValueError, match="unknown feature"):
        build_pregame_features(lab_db, game_ids=[gid], feature_keys=["nope"])
    # the acceptance check: a market key without include_market is rejected
    with pytest.raises(ValueError, match="include_market"):
        build_pregame_features(lab_db, game_ids=[gid], include_market=False, feature_keys=["opening_home_no_vig"])
    with pytest.raises(ValueError, match="unknown game ids"):
        build_pregame_features(lab_db, game_ids=["1999_01_AAA_BBB"], feature_keys=["rest_diff"])
    with pytest.raises(ValueError, match="kickoff_utc"):
        build_pregame_features(lab_db, game_ids=["2024_09_NOKO_AAA"], feature_keys=["rest_diff"])
