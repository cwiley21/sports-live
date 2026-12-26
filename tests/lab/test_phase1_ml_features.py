"""Unit tests for Track 1 Phase 1 ML features and presets (NFL rolling sums/diffs, points_total_pred, NBA player features)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import insert

from src.lab.availability import FEATURE_LEAD, RESULT_LAG
from src.lab.players.features import build_player_features, load_played_games
from src.lab.pregame.build import build_pregame_features
from src.lab.presets import PRESETS, list_presets
from src.lab.ratings import points_total, store
from src.lab.spec import SpecError, validate_spec
from src.models import Game, NflverseTeamGame, Player, PlayerGameStat
from src.nba_analytics.models import NbaPlayerGame, NbaTeamGame
from tests.lab._league import kickoff_for, seed_league
from tests.lab._pregame_helpers import add_game


def _insert_rich_tg(db, gid: str, team: str, opp: str, side: str, season: int, week: int, *,
                    plays: int, sum_epa: float, sum_succ: float, sum_poe: float, expl: int,
                    rz_trips: int, rz_td: int, pace_sec: float, npace_sec: float,
                    sacks: int, sack_d: int, turnovers: int) -> None:
    db.execute(insert(NflverseTeamGame.__table__), [{
        "game_id": gid, "team": team, "side": side, "season": season, "season_type": "REG",
        "week": week, "game_date": None, "opp": opp,
        "plays": plays, "sum_epa": sum_epa, "n_epa": plays,
        "sum_succ": sum_succ, "n_succ": plays,
        "sum_pass_oe": sum_poe, "n_pass_oe": plays,
        "expl": expl, "rz_trips": rz_trips, "rz_td": rz_td,
        "pace_sec": pace_sec, "pace_n": plays,
        "npace_sec": npace_sec, "npace_n": plays,
        "sacks": sacks, "sack_d": sack_d, "turnovers": turnovers,
    }])


def test_nfl_rolling_diffs_sums_and_rest_sum_are_exact_and_leak_free(lab_db):
    # Four prior weeks for AAA and BBB, plus a future week-5 game with extreme numbers that must not leak.
    for w in range(1, 5):
        g_a = f"2024_{w:02d}_X{w}_AAA"
        g_b = f"2024_{w:02d}_Y{w}_BBB"
        add_game(lab_db, g_a, 2024, w, "AAA", f"X{w}", home_score=24, away_score=17)
        add_game(lab_db, g_b, 2024, w, "BBB", f"Y{w}", home_score=21, away_score=20)
        _insert_rich_tg(lab_db, g_a, "AAA", f"X{w}", "off", 2024, w,
                        plays=60, sum_epa=6.0, sum_succ=30.0, sum_poe=3.0, expl=6,
                        rz_trips=4, rz_td=3, pace_sec=1500.0, npace_sec=1620.0,
                        sacks=2, sack_d=40, turnovers=1)
        _insert_rich_tg(lab_db, g_a, "AAA", f"X{w}", "def", 2024, w,
                        plays=50, sum_epa=-2.5, sum_succ=20.0, sum_poe=0.0, expl=2,
                        rz_trips=2, rz_td=1, pace_sec=1400.0, npace_sec=1500.0,
                        sacks=4, sack_d=40, turnovers=3)
        _insert_rich_tg(lab_db, g_b, "BBB", f"Y{w}", "off", 2024, w,
                        plays=70, sum_epa=3.5, sum_succ=28.0, sum_poe=-7.0, expl=7,
                        rz_trips=5, rz_td=2, pace_sec=2100.0, npace_sec=2100.0,
                        sacks=4, sack_d=40, turnovers=2)
        _insert_rich_tg(lab_db, g_b, "BBB", f"Y{w}", "def", 2024, w,
                        plays=60, sum_epa=3.0, sum_succ=24.0, sum_poe=0.0, expl=6,
                        rz_trips=4, rz_td=2, pace_sec=1800.0, npace_sec=1800.0,
                        sacks=2, sack_d=40, turnovers=1)

    target = "2024_05_BBB_AAA"
    add_game(lab_db, target, 2024, 5, "AAA", "BBB")
    lab_db.commit()
    feats_rest, _ = build_pregame_features(lab_db, game_ids=[target], feature_keys=["rest_sum"])
    assert feats_rest.loc[target, "rest_sum"] == pytest.approx(14.0)

    # Game inside RESULT_LAG of target (T-3h) and future game (T+1d) must not leak into rolling features.
    late = "2024_05_ZZZ_AAA"
    add_game(lab_db, late, 2024, 5, "AAA", "ZZZ",
             kickoff=kickoff_for(2024, 5) - timedelta(hours=3), home_score=99, away_score=0)
    _insert_rich_tg(lab_db, late, "AAA", "ZZZ", "off", 2024, 5,
                    plays=100, sum_epa=999.0, sum_succ=100.0, sum_poe=99.0, expl=99,
                    rz_trips=10, rz_td=10, pace_sec=5000.0, npace_sec=5000.0,
                    sacks=50, sack_d=50, turnovers=20)
    _insert_rich_tg(lab_db, late, "AAA", "ZZZ", "def", 2024, 5,
                    plays=100, sum_epa=-999.0, sum_succ=0.0, sum_poe=0.0, expl=0,
                    rz_trips=10, rz_td=0, pace_sec=100.0, npace_sec=100.0,
                    sacks=0, sack_d=50, turnovers=0)
    lab_db.commit()

    keys = [
        "roll_off_succ_l5_diff", "roll_off_succ_l5_sum",
        "roll_off_npace_l5_sum", "roll_off_plays_l5_sum",
        "roll_off_expl_l5_diff", "roll_off_rz_td_l5_sum",
        "roll_off_pass_oe_l5_diff", "roll_off_sack_rate_l5_diff",
        "roll_def_sack_rate_l5_diff", "roll_to_margin_l5_diff",
    ]
    feats, prov = build_pregame_features(lab_db, game_ids=[target], feature_keys=keys)
    r = feats.loc[target]
    assert r["roll_off_succ_l5_diff"] == pytest.approx(0.50 - 0.40)
    assert r["roll_off_succ_l5_sum"] == pytest.approx(0.50 + 0.40)
    assert r["roll_off_npace_l5_sum"] == pytest.approx(27.0 + 30.0)
    assert r["roll_off_plays_l5_sum"] == pytest.approx(60.0 + 70.0)
    assert r["roll_off_expl_l5_diff"] == pytest.approx(0.10 - 0.10)
    assert r["roll_off_rz_td_l5_sum"] == pytest.approx(0.75 + 0.40)
    assert r["roll_off_pass_oe_l5_diff"] == pytest.approx(0.05 - (-0.10))
    assert r["roll_off_sack_rate_l5_diff"] == pytest.approx(0.05 - 0.10)
    assert r["roll_def_sack_rate_l5_diff"] == pytest.approx(0.10 - 0.05)
    # AAA to_margin = 3 - 1 = +2 per game; BBB to_margin = 1 - 2 = -1 per game -> diff = +3
    assert r["roll_to_margin_l5_diff"] == pytest.approx(3.0)
    assert (prov.loc[target, keys].dropna() < feats.loc[target, "as_of"]).all()


def test_points_total_pred_reads_stored_fit_and_falls_back_to_nan(lab_db, monkeypatch):
    ns = seed_league(lab_db)
    target = ns.unplayed_ids[0]
    # Fewer than MIN_GAMES (100): total_points in params_json is None -> graceful NaN
    feats, prov = build_pregame_features(lab_db, game_ids=[target], feature_keys=["points_total_pred"],
                                         fit_missing=True, rating_min_plays=100)
    assert np.isnan(feats.loc[target, "points_total_pred"])
    assert pd.isna(prov.loc[target, "points_total_pred"])

    # Lower MIN_GAMES and force refit so total_points is populated in params_json
    monkeypatch.setattr(points_total, "MIN_GAMES", 5)
    lab_db.execute(store.RatingFit.__table__.delete())
    lab_db.commit()
    feats2, prov2 = build_pregame_features(lab_db, game_ids=[target], feature_keys=["points_total_pred"],
                                           fit_missing=True, rating_min_plays=100)
    val = feats2.loc[target, "points_total_pred"]
    assert np.isfinite(val) and 20.0 < val < 80.0
    assert prov2.loc[target, "points_total_pred"] < feats2.loc[target, "as_of"]


def test_nba_player_features_join_and_nan_fallback(lab_db):
    start = datetime(2025, 1, 1, 0, 0)  # naive UTC (games.game_date convention)
    p = Player(espn_id="nba_p1", sport="nba", name="Test Guard", current_team_id="10")
    p_other = Player(espn_id="nba_p2", sport="nba", name="Other Player", current_team_id="20")
    lab_db.add_all([p, p_other])
    lab_db.flush()

    # 7 games on consecutive/spaced days; game 6 is B2B from game 5 (days 0,2,4,6,8,9,11)
    days = [0, 2, 4, 6, 8, 9, 11]
    game_rows = []
    for i, d in enumerate(days):
        tip = start + timedelta(days=d)
        g = Game(espn_id=f"nba_g{i}", sport="nba", season=2025, season_type=2,
                 game_date=tip, home_team_id="10", away_team_id="20",
                 home_score=110, away_score=100, completed=True, state="post")
        lab_db.add(g)
        lab_db.flush()
        game_rows.append(g)
        lab_db.add(PlayerGameStat(
            player_id=p.id, game_id=g.id, team_id="10", opponent_team_id="20",
            home_away="home", did_not_play=False, sport="nba", season=2025, season_type=2,
            game_date=tip, min=30.0, pts=20 + i,
        ))
        lab_db.add(PlayerGameStat(
            player_id=p_other.id, game_id=g.id, team_id="20", opponent_team_id="10",
            home_away="away", did_not_play=False, sport="nba", season=2025, season_type=2,
            game_date=tip, min=28.0, pts=15,
        ))
        lab_db.add(NbaPlayerGame(
            game_id=g.id, player_id=p.id, team_id="10", season=2025, season_type=2,
            game_date=tip, minutes=30.0, pts=20 + i, fga=15, fgm=8, fg3m=2, fta=4, ftm=4,
            ast=5, tov=2, team_min=240, team_fga=80, team_fgm=40, team_fta=20, team_tov=10,
            calc_version=2,
        ))
        lab_db.add(NbaTeamGame(
            game_id=g.id, team_id="20", opp_team_id="10", season=2025, season_type=2,
            game_date=tip, is_home=False, pts=100, opp_pts=110,
            team_min=240, ot_periods=0, poss_game=100.0, calc_version=2,
        ))
    lab_db.commit()

    frame = load_played_games(lab_db, "nba", "pts", 2025, 2025)
    p1_mask = frame["player_key"] == "nba_p1"
    keys = ["pl_min_l5", "pl_min_l10", "pl_rate_per_min_l10", "pl_usg_l10",
            "pl_opp_pace_l10", "pl_opp_allowed_per100_l10", "pl_b2b"]
    feats, prov = build_player_features(frame, keys)
    p1 = feats[p1_mask].reset_index(drop=True)
    # Row 5 (day 9) follows day 8 -> B2B = 1.0; Row 6 (day 11) follows day 9 -> B2B = 0.0
    assert p1.loc[5, "pl_b2b"] == 1.0
    assert p1.loc[6, "pl_b2b"] == 0.0
    assert p1.loc[6, "pl_min_l5"] == pytest.approx(30.0)
    assert p1.loc[6, "pl_min_l10"] == pytest.approx(30.0)
    # Prior 6 games pts: 20,21,22,23,24,25 -> mean = 22.5, per 30 min = 0.75
    assert p1.loc[6, "pl_rate_per_min_l10"] == pytest.approx(22.5 / 30.0)
    # usage = (15 + 0.44*4 + 2) * (240/5) / (30 * (80 + 0.44*20 + 10)) = 18.76 * 48 / (30 * 98.8)
    expected_usg = (18.76 * 48.0) / (30.0 * 98.8)
    assert p1.loc[6, "pl_usg_l10"] == pytest.approx(expected_usg)
    assert p1.loc[6, "pl_opp_pace_l10"] == pytest.approx(100.0)
    # Opponent team 20 allowed p1 (20..25) per game with poss=100 -> mean = 22.5 per 100 poss
    assert p1.loc[6, "pl_opp_allowed_per100_l10"] == pytest.approx(22.5)
    assert (prov.loc[p1_mask & (feats["n_prior"] > 0), "latest_source"] < feats.loc[p1_mask & (feats["n_prior"] > 0), "as_of"]).all()

    # Leakage check: poisoning game 6 (the last game) leaves rows 0..5 identical
    poisoned = frame.copy()
    last_kick = frame["kickoff_utc"].max()
    poisoned.loc[poisoned["kickoff_utc"] >= last_kick - FEATURE_LEAD, ["stat", "minutes", "usg_num", "opp_poss"]] = 9999.0
    dirty, _ = build_player_features(poisoned, keys)
    early = (frame["kickoff_utc"] < last_kick).to_numpy()
    assert np.allclose(feats.loc[early, keys].to_numpy(dtype=float),
                       dirty.loc[early, keys].to_numpy(dtype=float), equal_nan=True)

    # Safe NaN fallback when optional NBA columns are missing in synthetic unit-test DataFrames
    minimal = frame[["player_key", "game_id", "season", "kickoff_utc", "opp_team_id", "home", "stat", "usage"]].copy()
    min_feats, _ = build_player_features(minimal, keys)
    assert min_feats[["pl_min_l5", "pl_usg_l10", "pl_opp_pace_l10", "pl_opp_allowed_per100_l10"]].isna().all().all()


def test_nba_player_feature_keys_rejected_for_nfl_and_presets_valid():
    with pytest.raises(SpecError) as ei:
        validate_spec({"sport": "nfl", "target": "player_stat", "stat": "rush_yds", "variant": "performance",
                       "features": ["pl_min_l5"], "model_type": "ridge", "first_test_season": 2019})
    assert ei.value.code == "feature_sport_mismatch"

    listed = {p["id"]: p for p in list_presets()}
    assert {"nfl_game_total_v2", "nfl_game_margin_v1", "nba_player_props_lgbm"} <= set(listed)
    for pid in PRESETS:
        validate_spec(listed[pid]["spec"])
