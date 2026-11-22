"""NBA pregame features: as-of correctness, Eastern-day rest, pooled net rating, lag and missing data."""
from datetime import datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from src.lab.availability import RESULT_LAG
from src.lab.baselines.elo import compute_elo
from src.lab.nba.features import (
    NBA_ELO_CARRY, NBA_ELO_HFA, NBA_ELO_K, NBA_FEATURE_KEYS, block_key, build_nba_features,
)
from src.lab.pregame.catalog import CATALOG, features_for
from tests.lab._nba_helpers import add_nba_game, add_nba_team_game, seed_nba_league

NBA_KW = dict(k=NBA_ELO_K, hfa=NBA_ELO_HFA, season_carry=NBA_ELO_CARRY)


def _same(a: pd.DataFrame, b: pd.DataFrame, idx: str) -> bool:
    return a.loc[[idx]].equals(b.loc[[idx]])


def test_nba_keys_equal_the_catalog_and_nfl_list_is_untouched():
    assert len(NBA_FEATURE_KEYS) == 6
    assert list(NBA_FEATURE_KEYS) == [k for k, d in CATALOG.items() if d.sport == "nba"]
    assert features_for("nba", "performance") == list(NBA_FEATURE_KEYS)
    assert not any(k.startswith("nba_") for k in features_for("nfl", "performance"))
    assert len(features_for("nfl", "performance")) == 19  # 16 + 3 availability (15.1-14)


def test_as_of_is_tip_minus_sixty_minutes_for_every_row(lab_db):
    ns = seed_nba_league(lab_db)
    features, _ = build_nba_features(lab_db)
    assert len(features) == len(ns.espn_ids)
    assert ((features["as_of"] - features["kickoff_utc"]) == timedelta(minutes=-60)).all()
    assert str(features["kickoff_utc"].dt.tz) == "UTC"


def test_first_game_elo_is_just_home_court(lab_db):
    ns = seed_nba_league(lab_db)
    features, _ = build_nba_features(lab_db)
    assert features.loc[ns.espn_ids[0], "nba_elo_diff"] == pytest.approx(NBA_ELO_HFA)


def _poison_from(db, as_of):
    db.execute(text("UPDATE games SET home_score = 0, away_score = 150 WHERE sport = 'nba' AND game_date >= :t"),
               {"t": as_of})
    db.execute(text("UPDATE nba_team_game SET pts = 0, opp_pts = 150, poss_game = 50 WHERE game_date >= :t"),
               {"t": as_of})
    db.commit()


def test_poisoning_everything_at_or_after_as_of_leaves_the_row_unchanged(lab_db):
    ns = seed_nba_league(lab_db)
    lab_db.commit()
    target = ns.espn_ids[18]
    before, prov_before = build_nba_features(lab_db)
    as_of = before.loc[target, "as_of"].tz_localize(None).to_pydatetime()
    assert before.loc[target, list(NBA_FEATURE_KEYS)].notna().all()
    _poison_from(lab_db, as_of)
    after, prov_after = build_nba_features(lab_db)
    assert _same(before, after, target) and _same(prov_before, prov_after, target)
    # every game before the target is also unaffected, so the poison really only touches the future
    earlier = [e for e in ns.espn_ids if before.loc[e, "kickoff_utc"] < before.loc[target, "kickoff_utc"]]
    assert before.loc[earlier].equals(after.loc[earlier])


def test_poisoning_an_earlier_game_does_change_the_row(lab_db):
    ns = seed_nba_league(lab_db)
    lab_db.commit()
    target = ns.espn_ids[18]
    before, _ = build_nba_features(lab_db)
    lab_db.execute(text("UPDATE games SET home_score = 0, away_score = 150 WHERE espn_id = :e"),
                   {"e": ns.espn_ids[10]})
    lab_db.commit()
    after, _ = build_nba_features(lab_db)
    assert not _same(before, after, target)


def test_rest_counts_eastern_calendar_days_and_a_02_utc_tip_is_the_previous_evening(lab_db):
    # 22:00 UTC Jan 10 = 17:00 ET Jan 10; 02:00 UTC Jan 11 = 21:00 ET Jan 10 -> same Eastern date -> 0 days
    add_nba_game(lab_db, "e1", 2026, datetime(2026, 1, 7, 0, 0), "A", "C", 100, 90)
    add_nba_game(lab_db, "e2", 2026, datetime(2026, 1, 9, 0, 0), "B", "D", 100, 90)
    add_nba_game(lab_db, "e3", 2026, datetime(2026, 1, 10, 22, 0), "A", "D", 100, 90)
    add_nba_game(lab_db, "e4", 2026, datetime(2026, 1, 11, 2, 0), "A", "B")   # A: 0 days, B: Jan 8 ET -> 2 days
    add_nba_game(lab_db, "e5", 2026, datetime(2026, 1, 14, 0, 30), "D", "A")  # Jan 13 ET: D last Jan 10 -> 3, A -> 3
    features, _ = build_nba_features(lab_db)
    assert features.loc["e4", "nba_rest_diff"] == 0 - 2
    assert features.loc["e4", "nba_b2b_home"] == 0.0 and features.loc["e4", "nba_b2b_away"] == 0.0
    assert features.loc["e5", "nba_rest_diff"] == 0.0
    # first game of a team's season has no rest
    assert pd.isna(features.loc["e1", "nba_rest_diff"]) and pd.isna(features.loc["e1", "nba_b2b_home"])


def test_rest_is_capped_at_seven_days(lab_db):
    add_nba_game(lab_db, "c1", 2026, datetime(2026, 1, 1, 2, 0), "A", "B", 100, 90)
    add_nba_game(lab_db, "c2", 2026, datetime(2026, 1, 3, 2, 0), "C", "D", 100, 90)
    add_nba_game(lab_db, "c3", 2026, datetime(2026, 1, 20, 2, 0), "A", "C")
    features, _ = build_nba_features(lab_db)
    assert features.loc["c3", "nba_rest_diff"] == 0.0  # 7 and 7 after the cap


def test_back_to_back_flag_uses_the_previous_eastern_day(lab_db):
    add_nba_game(lab_db, "b1", 2026, datetime(2026, 1, 5, 0, 0), "A", "B", 100, 90)   # Jan 4 ET
    add_nba_game(lab_db, "b2", 2026, datetime(2026, 1, 6, 1, 0), "A", "C")            # Jan 5 ET -> b2b for A
    features, _ = build_nba_features(lab_db)
    assert features.loc["b2", "nba_b2b_home"] == 1.0
    assert pd.isna(features.loc["b2", "nba_b2b_away"])  # C has no earlier game


def test_null_score_game_gets_features_and_causes_no_elo_update(lab_db):
    add_nba_game(lab_db, "n1", 2026, datetime(2026, 1, 1, 0, 0), "A", "B", 110, 100)
    add_nba_game(lab_db, "n2", 2026, datetime(2026, 1, 3, 0, 0), "A", "C")             # unplayed, null scores
    add_nba_game(lab_db, "n3", 2026, datetime(2026, 1, 6, 0, 0), "A", "C")
    features, _ = build_nba_features(lab_db)
    rows = [
        {"game_id": "n1", "season": 2026, "home_team": "A", "away_team": "B", "home_score": 110, "away_score": 100},
        {"game_id": "n2", "season": 2026, "home_team": "A", "away_team": "C", "home_score": None, "away_score": None},
        {"game_id": "n3", "season": 2026, "home_team": "A", "away_team": "C", "home_score": None, "away_score": None},
    ]
    pre = compute_elo(rows, **NBA_KW)
    assert features.loc["n2", "nba_elo_diff"] == pytest.approx(pre["n2"].home_pre - pre["n2"].away_pre + NBA_ELO_HFA)
    assert features.loc["n3", "nba_elo_diff"] == pytest.approx(features.loc["n2", "nba_elo_diff"])
    assert features.loc["n3", "nba_elo_diff"] > NBA_ELO_HFA  # A is above 1500 after its one win


def test_only_regular_season_games_feed_features(lab_db):
    add_nba_game(lab_db, "r1", 2026, datetime(2026, 1, 1, 0, 0), "A", "B", 110, 100)
    add_nba_game(lab_db, "r2", 2026, datetime(2026, 1, 8, 0, 0), "A", "B")
    base, _ = build_nba_features(lab_db)
    add_nba_game(lab_db, "p1", 2026, datetime(2026, 1, 4, 0, 0), "A", "B", 40, 150, season_type=3)
    add_nba_game(lab_db, "p2", 2026, datetime(2026, 1, 5, 0, 0), "A", "B", 40, 150, season_type=1)
    add_nba_game(lab_db, "f1", 2026, datetime(2026, 1, 6, 0, 0), "A", "B", 40, 150, sport="nfl")
    after, _ = build_nba_features(lab_db)
    assert list(after.index) == ["r1", "r2"]
    assert base.loc[["r2"]].equals(after.loc[["r2"]])


def test_unknown_ids_and_keys_are_rejected(lab_db):
    add_nba_game(lab_db, "u1", 2026, datetime(2026, 1, 1, 0, 0), "A", "B")
    with pytest.raises(ValueError):
        build_nba_features(lab_db, game_ids=["nope"])
    with pytest.raises(ValueError):
        build_nba_features(lab_db, feature_keys=["elo_diff"])
    only, _ = build_nba_features(lab_db, game_ids=["u1"], feature_keys=["nba_elo_diff"])
    assert list(only.columns[:1]) == ["nba_elo_diff"] and list(only.index) == ["u1"]


def test_block_key_is_the_iso_week_of_the_eastern_date():
    assert block_key(datetime(2026, 1, 15, 3, 0)) == block_key(datetime(2026, 1, 14, 20, 0))  # both Jan 14 ET
    assert block_key(datetime(2026, 1, 15, 3, 0)) == 202603
    assert block_key(datetime(2026, 1, 12, 4, 0)) == 202602   # 23:00 ET Sunday Jan 11
    assert block_key(datetime(2026, 1, 12, 6, 0)) == 202603   # Monday Jan 12 ET
    assert block_key(datetime(2027, 1, 1, 12, 0)) == 202653


# ---------------------------------------------------------------- net rating, lag and missing data (task 2)

def _pooled(rows, team, as_of, window=None):
    """Independent re-computation: pooled margin per 100 possessions over known games of one team."""
    mine = sorted((r for r in rows if r["team"] == team and r["tip"] + RESULT_LAG < as_of), key=lambda r: r["tip"])
    if window:
        mine = mine[-window:]
    if len(mine) < 3:
        return None
    return 100 * sum(r["pts"] - r["opp"] for r in mine) / sum(r["poss"] for r in mine)


def _team_rows(db):
    got = db.execute(text("SELECT team_id, game_date, pts, opp_pts, poss_game FROM nba_team_game")).fetchall()
    return [{"team": r[0], "tip": r[1], "pts": r[2], "opp": r[3], "poss": r[4]} for r in got]


def test_net_rating_is_pooled_and_matches_an_independent_calculation(lab_db):
    ns = seed_nba_league(lab_db)
    lab_db.commit()
    rows = _team_rows(lab_db)
    features, _ = build_nba_features(lab_db)
    for eid in (ns.espn_ids[25], ns.espn_ids[27]):
        g = lab_db.execute(text("SELECT home_team_id, away_team_id FROM games WHERE espn_id = :e"), {"e": eid}).one()
        as_of = features.loc[eid, "as_of"].tz_localize(None).to_pydatetime()
        for key, window in (("nba_net_rtg_season_diff", None), ("nba_net_rtg_l10_diff", 10)):
            exp = _pooled(rows, g[0], as_of, window) - _pooled(rows, g[1], as_of, window)
            assert features.loc[eid, key] == pytest.approx(exp)
    # the two windows differ once teams have more than ten games (12 each by day 24)
    last = ns.espn_ids[27]
    assert features.loc[last, "nba_net_rtg_season_diff"] != pytest.approx(features.loc[last, "nba_net_rtg_l10_diff"])


def test_fewer_than_three_prior_known_games_is_nan(lab_db):
    ns = seed_nba_league(lab_db)
    features, _ = build_nba_features(lab_db)
    assert features.loc[ns.espn_ids[:4], ["nba_net_rtg_season_diff", "nba_net_rtg_l10_diff"]].isna().all().all()
    assert features.loc[ns.espn_ids[0], "nba_elo_diff"] == pytest.approx(NBA_ELO_HFA)  # other features unaffected


def _five_hour_fixture(db):
    """X and Y meet three times; then P (X vs Z) tips 5 hours before the target T (X vs Y, 05:00 UTC)."""
    specs = [("g1", datetime(2026, 1, 5, 0, 0), "X", "Y", 110, 100, 100.0),
             ("g2", datetime(2026, 1, 7, 0, 0), "Y", "X", 98, 105, 96.0),
             ("g3", datetime(2026, 1, 9, 0, 0), "X", "Y", 120, 101, 104.0)]
    for eid, tip, home, away, hs, as_, poss in specs:
        pk = add_nba_game(db, eid, 2026, tip, home, away, hs, as_)
        add_nba_team_game(db, pk, home, away, True, hs, as_, poss, tip, season=2026)
        add_nba_team_game(db, pk, away, home, False, as_, hs, poss, tip, season=2026)
    p_tip = datetime(2026, 1, 20, 0, 0)  # 19:00 ET Jan 19
    pk = add_nba_game(db, "P", 2026, p_tip, "X", "Z", 200, 50)
    add_nba_team_game(db, pk, "X", "Z", True, 200, 50, 100.0, p_tip, season=2026)
    add_nba_team_game(db, pk, "Z", "X", False, 50, 200, 100.0, p_tip, season=2026)
    add_nba_game(db, "T", 2026, datetime(2026, 1, 20, 5, 0), "X", "Y")  # midnight Jan 20 ET
    return specs


def test_a_game_inside_the_result_lag_counts_for_rest_but_not_for_net_rating_or_elo(lab_db):
    specs = _five_hour_fixture(lab_db)
    features, prov = build_nba_features(lab_db)
    row = features.loc["T"]
    # b2b and rest include P (previous Eastern day); Y's last game was Jan 8 ET -> 11 days -> capped at 7
    assert row["nba_b2b_home"] == 1.0
    assert row["nba_rest_diff"] == 1 - 7

    # net rating uses only g1..g3, never P's 200-50 result
    def rating(team):
        diff = poss = 0.0
        for _, _, home, away, hs, as_, p in specs:
            diff += (hs - as_) * (1 if home == team else -1)
            poss += p
        return 100 * diff / poss

    assert row["nba_net_rtg_season_diff"] == pytest.approx(rating("X") - rating("Y"))
    assert prov.loc["T", "nba_net_rtg_season_diff"] == pd.Timestamp("2026-01-09 00:00", tz="UTC")
    # Elo replays with P unscored: equals the in-flight-excluded value and differs from the all-scored one
    rows = [{"game_id": e, "season": 2026, "home_team": h, "away_team": a, "home_score": hs, "away_score": s}
            for e, _, h, a, hs, s, _ in specs]
    base = rows + [{"game_id": "P", "season": 2026, "home_team": "X", "away_team": "Z", "home_score": None,
                    "away_score": None},
                   {"game_id": "T", "season": 2026, "home_team": "X", "away_team": "Y", "home_score": None,
                    "away_score": None}]
    scored = [dict(r, home_score=200, away_score=50) if r["game_id"] == "P" else r for r in base]
    excl = compute_elo(base, **NBA_KW)["T"]
    incl = compute_elo(scored, **NBA_KW)["T"]
    assert row["nba_elo_diff"] == pytest.approx(excl.home_pre - excl.away_pre + NBA_ELO_HFA)
    assert row["nba_elo_diff"] != pytest.approx(incl.home_pre - incl.away_pre + NBA_ELO_HFA)


def test_missing_crosswalk_gives_nan_net_rating_and_finite_elo(lab_db):
    # no nba_team_game rows at all (the Phase 14 derive job has not run)
    for d in range(6):
        add_nba_game(lab_db, f"m{d}", 2026, datetime(2026, 1, 2 + d, 1, 0), "A" if d % 2 else "B",
                     "C" if d % 2 else "D", 100 + d, 95)
    add_nba_game(lab_db, "mt", 2026, datetime(2026, 1, 12, 1, 0), "A", "B")
    features, _ = build_nba_features(lab_db)
    assert features["nba_net_rtg_season_diff"].isna().all() and features["nba_net_rtg_l10_diff"].isna().all()
    assert features["nba_elo_diff"].notna().all()
    assert features.loc["mt", ["nba_rest_diff", "nba_b2b_home"]].notna().all()


def test_null_possessions_are_excluded_not_zero(lab_db):
    _five_hour_fixture(lab_db)
    pk = lab_db.execute(text("SELECT id FROM games WHERE espn_id = 'g1'")).scalar()
    lab_db.execute(text("UPDATE nba_team_game SET poss_game = NULL WHERE game_id = :p"), {"p": pk})
    lab_db.commit()
    features, _ = build_nba_features(lab_db)
    assert pd.isna(features.loc["T", "nba_net_rtg_season_diff"])  # only g2 and g3 remain: below the 3-game floor


def test_whole_league_provenance_is_strictly_before_as_of(lab_db):
    seed_nba_league(lab_db)
    features, prov = build_nba_features(lab_db)
    assert list(prov.columns) == list(NBA_FEATURE_KEYS) and list(prov.index) == list(features.index)
    for key in NBA_FEATURE_KEYS:
        stamp = prov[key]
        assert (stamp.dropna() < features.loc[stamp.dropna().index, "as_of"]).all(), key
        if key != "nba_elo_diff":  # every non-null schedule or net value names the game it depends on
            assert stamp[features[key].notna()].notna().all(), key
    # result-based values depend on games whose result was known (tip + lag before as_of)
    for key in ("nba_elo_diff", "nba_net_rtg_season_diff", "nba_net_rtg_l10_diff"):
        stamp = prov[key].dropna()
        assert (stamp + RESULT_LAG < features.loc[stamp.index, "as_of"]).all(), key
