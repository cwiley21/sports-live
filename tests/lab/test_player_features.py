"""Point-in-time player features: values, thresholds, the result-lag rule, poison and provenance (plan 15.1-19)."""
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from src.lab.availability import FEATURE_LEAD, RESULT_LAG
from src.lab.players.features import MIN_PRIOR, build_player_features, load_played_games
from src.models import PlayerGameStat
from tests.lab._player_helpers import seed_player_league

START = datetime(2024, 1, 1, 0, 0, tzinfo=timezone.utc)
ALL = ["pl_stat_l5", "pl_stat_l10", "pl_stat_season", "pl_vol_l5", "pl_opp_allowed_l10", "pl_home",
       "pl_rest_days"]


def history(stats, usage=None, days=1.0, season=2024, opp="D", player="A", start=START):
    n = len(stats)
    return pd.DataFrame({
        "player_key": player, "game_id": [f"{player}{i:03d}" for i in range(n)], "season": season,
        "kickoff_utc": [start + timedelta(days=days * i) for i in range(n)], "opp_team_id": opp,
        "home": [i % 2 == 0 for i in range(n)], "stat": [float(s) for s in stats],
        "usage": [float(u) for u in (usage if usage is not None else [30] * n)]})


def test_each_feature_value_on_a_hand_made_history():
    stats = [10, 12, 14, 16, 18, 20, 22, 24, 26, 28, 30, 32]
    f = history(stats, usage=[20, 22, 24, 26, 28, 30, 32, 34, 36, 38, 40, 42])
    feats, _ = build_player_features(f, ALL)
    i = 11   # eleven prior games, all more than 7 hours earlier
    assert feats.loc[i, "n_prior"] == 11
    assert feats.loc[i, "pl_stat_l5"] == pytest.approx(np.mean(stats[6:11]))
    assert feats.loc[i, "pl_stat_l10"] == pytest.approx(np.mean(stats[1:11]))
    assert feats.loc[i, "pl_stat_season"] == pytest.approx(np.mean(stats[:11]))
    assert feats.loc[i, "pl_vol_l5"] == pytest.approx(np.mean([32, 34, 36, 38, 40]))
    assert feats.loc[i, "pl_rest_days"] == pytest.approx(1.0)
    assert feats.loc[i, "pl_home"] == 0.0 and feats.loc[0, "pl_home"] == 1.0


def test_thresholds_need_three_five_and_five_prior_games():
    feats, _ = build_player_features(history([10] * 8), ALL)
    n = feats["n_prior"].tolist()
    assert n == list(range(8))
    assert feats["pl_stat_l5"].isna().tolist() == [True, True, True, False, False, False, False, False]
    assert feats["pl_stat_season"].isna().tolist() == [True, True, True, False, False, False, False, False]
    assert feats["pl_vol_l5"].isna().tolist() == [True, True, True, False, False, False, False, False]
    assert feats["pl_stat_l10"].isna().tolist() == [True] * 5 + [False] * 3
    assert MIN_PRIOR == 5 and bool((feats["n_prior"] >= MIN_PRIOR).sum() == 3)


def test_the_season_mean_resets_at_a_new_season():
    a = history([100, 100, 100, 100], season=2023)
    b = history([1, 2, 3, 4, 5], season=2024, start=START + timedelta(days=100))
    f = pd.concat([a, b], ignore_index=True)
    f["game_id"] = [f"g{i}" for i in range(len(f))]
    feats, _ = build_player_features(f, ["pl_stat_season", "pl_stat_l5"])
    assert feats.loc[8, "pl_stat_season"] == pytest.approx(2.5)   # games 1 to 4 of the new season
    assert feats.loc[8, "pl_stat_l5"] == pytest.approx(22.0)      # (100 + 1 + 2 + 3 + 4) / 5 crosses the season
    assert feats.loc[5, "pl_stat_season"] != feats.loc[5, "pl_stat_season"]   # only 1 game this season: NaN


def test_a_game_inside_the_result_lag_window_is_not_a_prior_game():
    f = history([10, 20, 30, 40, 50, 60])
    f.loc[5, "kickoff_utc"] = f.loc[4, "kickoff_utc"] + timedelta(hours=6, minutes=59)   # 7h - 1 min later
    feats, _ = build_player_features(f, ["pl_stat_l5"])
    assert feats.loc[5, "n_prior"] == 4          # game 4 started less than lag + lead earlier
    f.loc[5, "kickoff_utc"] = f.loc[4, "kickoff_utc"] + timedelta(hours=7, minutes=1)
    feats, _ = build_player_features(f, ["pl_stat_l5"])
    assert feats.loc[5, "n_prior"] == 5


def test_rest_days_are_capped_at_fourteen():
    feats, _ = build_player_features(history([1, 2, 3, 4, 5, 6], days=30.0), ["pl_rest_days"])
    assert feats.loc[3, "pl_rest_days"] == 14.0


def test_opponent_allowed_is_the_mean_of_the_defenses_last_ten_totals():
    rows = []
    for g in range(8):      # team D allowed (g + 1) * 10 in total on day g, split over two players
        for p, share in (("A", 0.25), ("B", 0.75)):
            rows.append({"player_key": p, "game_id": f"G{g}", "season": 2024,
                         "kickoff_utc": START + timedelta(days=g), "opp_team_id": "D", "home": True,
                         "stat": (g + 1) * 10 * share, "usage": 1.0})
    f = pd.DataFrame(rows)
    feats, _ = build_player_features(f, ["pl_opp_allowed_l10"])
    by_game = feats.groupby(f["game_id"])["pl_opp_allowed_l10"].first()
    assert np.isnan(by_game["G4"])                                  # four earlier games: not enough
    assert by_game["G5"] == pytest.approx(np.mean([10, 20, 30, 40, 50]))
    assert by_game["G7"] == pytest.approx(np.mean([10, 20, 30, 40, 50, 60, 70]))


def test_poisoning_games_at_or_after_as_of_leaves_the_row_unchanged():
    stats = [5, 9, 12, 7, 11, 14, 8, 10, 13, 6, 15, 9, 12, 10]
    base = history(stats, usage=[20 + s for s in stats])
    # a second player on the same opponent so the opponent-allowed feature has data too
    other = history([3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16], player="B")
    f = pd.concat([base, other], ignore_index=True)
    i = 9
    as_of = f.loc[i, "kickoff_utc"] - FEATURE_LEAD
    clean, _ = build_player_features(f, ALL)
    poisoned = f.copy()
    late = poisoned["kickoff_utc"] >= as_of
    poisoned.loc[late, "stat"] = 9999.0
    poisoned.loc[late, "usage"] = 9999.0
    dirty, _ = build_player_features(poisoned, ALL)
    for idx in np.flatnonzero(f["kickoff_utc"] <= f.loc[i, "kickoff_utc"]):
        a, b = clean.loc[idx, ALL], dirty.loc[idx, ALL]
        assert np.allclose(a.to_numpy(dtype=float), b.to_numpy(dtype=float), equal_nan=True)


def test_provenance_is_strictly_before_as_of():
    f = history([1, 2, 3, 4, 5, 6, 7, 8])
    feats, prov = build_player_features(f, ["pl_stat_l5"])
    known = prov["latest_source"].notna()
    assert known.sum() == len(f) - 1 and pd.isna(prov.loc[0, "latest_source"])
    assert (prov.loc[known, "latest_source"] < feats.loc[known, "as_of"]).all()
    assert (feats["as_of"] == f["kickoff_utc"] - FEATURE_LEAD).all()
    # the latest source is exactly the newest usable prior game plus the result lag
    assert prov.loc[3, "latest_source"] == f.loc[2, "kickoff_utc"] + RESULT_LAG


def test_no_prior_games_leave_every_value_empty():
    feats, _ = build_player_features(history([10]), ALL)
    assert feats.loc[0, "n_prior"] == 0
    assert feats[["pl_stat_l5", "pl_stat_l10", "pl_rest_days"]].isna().all().all()


# ---- through the database loader --------------------------------------------------------------------

def test_the_loader_drops_players_who_did_not_play_and_uses_espn_game_ids(lab_db):
    league = seed_player_league(lab_db, "nba")
    frame = load_played_games(lab_db, "nba", "pts", 2017, 2100)
    n_played = sum(1 for r in league.pgs.values() if not r.did_not_play)
    assert len(frame) == n_played
    assert set(frame["game_id"]) == {g["espn_id"] for g in league.games}
    assert frame["kickoff_utc"].dt.tz is not None


def test_database_poison_of_the_last_season_leaves_earlier_rows_unchanged(lab_db):
    seed_player_league(lab_db, "nba")
    before = load_played_games(lab_db, "nba", "pts", 2017, 2100)
    fb, _ = build_player_features(before, ALL)
    lab_db.query(PlayerGameStat).filter(PlayerGameStat.season == 2022).update(
        {PlayerGameStat.pts: 9999, PlayerGameStat.min: 48.0})
    lab_db.commit()
    after = load_played_games(lab_db, "nba", "pts", 2017, 2100)
    fa, _ = build_player_features(after, ALL)
    early = (before["season"] < 2022).to_numpy()
    assert early.sum() > 1000
    assert np.allclose(fb.loc[early, ALL].to_numpy(dtype=float), fa.loc[early, ALL].to_numpy(dtype=float),
                       equal_nan=True)


# ---- prop-line name matching (ENG-WR-02) ---------------------------------------------------------------

@pytest.mark.parametrize("a, b", [
    ("Marvin Bagley III", "Marvin Bagley"), ("Jaren Jackson Jr.", "Jaren Jackson"),
    ("Jaren Jackson, Jr.", "jaren jackson"), ("Gary Payton II", "Gary Payton"), ("Tim Hardaway Sr", "tim hardaway"),
    ("Kenyon Martin IV", "Kenyon Martin"), ("P.J. Washington", "PJ Washington"), ("Nikola Jokić", "Nikola Jokic"),
])
def test_fold_name_drops_punctuation_accents_and_generational_suffixes(a, b):
    from src.lab.players.features import fold_name
    assert fold_name(a) == fold_name(b)


def test_fold_name_keeps_a_suffix_word_that_is_the_whole_name():
    from src.lab.players.features import fold_name
    assert fold_name("Jr") == "jr" and fold_name("Josh Allen") == "josh allen"


def _prop_rows(names_and_keys, game="G1"):
    kick = pd.Timestamp("2024-01-10 00:00", tz="UTC")
    return pd.DataFrame({"game_id": game, "player_key": [k for _, k in names_and_keys],
                         "player_name": [n for n, _ in names_and_keys], "kickoff_utc": kick})


def _stored_line(db, name, line, game="G1"):
    from tests.lab._player_helpers import add_prop_history
    add_prop_history(db, "nba", game, name, "player_points", line, datetime(2024, 1, 9, 21, 0, tzinfo=timezone.utc))


def test_two_players_in_one_game_with_the_same_folded_name_get_no_line(lab_db):
    """NFL Josh Allen (QB) and Josh Allen (edge) in one game: a name-keyed line cannot be attributed to either."""
    from src.lab.players.features import attach_prop_lines
    _stored_line(lab_db, "Josh Allen", 20.5)
    _stored_line(lab_db, "Other Guy", 7.5)
    lab_db.commit()
    rows = _prop_rows([("Josh Allen", "p1"), ("Josh Allen", "p2"), ("Other Guy", "p3")])
    out = attach_prop_lines(lab_db, rows, "nba", "pts")
    assert np.isnan(out["prop_line_asof"].iloc[0]) and np.isnan(out["prop_line_asof"].iloc[1])
    assert out["prop_line_asof"].iloc[2] == 7.5
    assert out.attrs["n_name_collisions"] == 2


def test_a_suffix_mismatch_still_matches_and_spelling_variants_pick_the_same_line_every_time(lab_db):
    from src.lab.players.features import attach_prop_lines
    _stored_line(lab_db, "Marvin Bagley", 11.5)                 # the Odds API drops the suffix
    _stored_line(lab_db, "PJ Washington", 14.5)
    _stored_line(lab_db, "P.J. Washington", 13.5)               # a second spelling from another fetch
    lab_db.commit()
    rows = _prop_rows([("Marvin Bagley III", "p1"), ("P.J. Washington", "p2")])
    first = attach_prop_lines(lab_db, rows, "nba", "pts")
    assert first["prop_line_asof"].iloc[0] == 11.5
    assert first["prop_line_asof"].iloc[1] == 13.5              # sorted-first stored spelling: "P.J. Washington"
    for _ in range(3):
        again = attach_prop_lines(lab_db, rows, "nba", "pts")
        assert again["prop_line_asof"].tolist() == first["prop_line_asof"].tolist()
    assert first.attrs["n_name_collisions"] == 0


# ---- row cap (ENG-WR-05) -------------------------------------------------------------------------------

@pytest.mark.parametrize("sport, stat", [("nba", "pts"), ("nfl", "rush_yds")])
def test_the_row_count_matches_the_loader_and_leaves_out_did_not_play_rows(lab_db, sport, stat):
    from src.lab.players.features import count_player_games
    league = seed_player_league(lab_db, sport)
    n = count_player_games(lab_db, sport, stat, 2017, 2100)
    assert n == len(load_played_games(lab_db, sport, stat, 2017, 2100))
    if sport == "nba":
        assert any(r.did_not_play for r in league.pgs.values()) and n < len(league.pgs)


def test_a_game_with_no_known_stat_is_not_counted_as_zero_allowed():
    """ENG-IN-08: an all-NaN opponent game (a synthetic unplayed row) must not enter the allowed window as 0."""
    base = history([10, 12, 14, 16, 18, 20, 22, 24], days=2.0)
    unknown = pd.DataFrame({"player_key": "B", "game_id": "B000", "season": 2024,
                            "kickoff_utc": [START + timedelta(days=1)], "opp_team_id": "D", "home": [True],
                            "stat": [np.nan], "usage": [np.nan]})
    clean, _ = build_player_features(base, ["pl_opp_allowed_l10"])
    mixed, _ = build_player_features(pd.concat([base, unknown], ignore_index=True), ["pl_opp_allowed_l10"])
    assert np.allclose(clean["pl_opp_allowed_l10"].to_numpy(), mixed["pl_opp_allowed_l10"].to_numpy()[:len(base)],
                       equal_nan=True)
    assert np.isfinite(clean["pl_opp_allowed_l10"].to_numpy()).any()
