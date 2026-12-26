"""Starter experiments for the builder (plan 15.1-19, LAB-151-12).

A preset is a plain ExperimentSpec dict with a name and a one-sentence description. `list_presets()` validates
each one with the same `validate_spec` an analyst's request goes through, so a preset that drifts out of the
catalog raises instead of being dropped silently.
"""
from __future__ import annotations

from src.lab.spec import validate_spec

PRESETS = {
    "nba_points_vs_prop_line": {
        "name": "NBA points vs prop line",
        "description": "Predict a player's points from recent form, usage, opponent and rest, then compare "
                       "with his last-10 mean and the closing points prop line where one was captured.",
        "spec": {"sport": "nba", "target": "player_stat", "stat": "pts", "variant": "performance",
                 "features": ["pl_stat_l5", "pl_stat_l10", "pl_stat_season", "pl_vol_l5",
                              "pl_opp_allowed_l10", "pl_home", "pl_rest_days"],
                 "model_type": "ridge", "params": {"alpha": 10.0}, "first_test_season": 2023},
    },
    "nfl_game_total": {
        "name": "NFL game total",
        "description": "Predict the combined score of an NFL game from team strength, rest, recent offensive "
                       "and defensive efficiency and wind.",
        "spec": {"sport": "nfl", "target": "total_points", "variant": "performance",
                 "features": ["elo_diff", "rest_diff", "roll_off_epa_l5_diff", "roll_def_epa_l5_diff",
                              "wx_wind_mph"],
                 "model_type": "ridge", "params": {"alpha": 10.0}, "first_test_season": 2022},
    },
    "nfl_game_total_v2": {
        "name": "NFL game total v2",
        "description": "Predict the combined score of an NFL game from opponent-adjusted points ratings, "
                       "rolling offensive and defensive sums, neutral pace, indoor status and combined rest.",
        "spec": {"sport": "nfl", "target": "total_points", "variant": "performance",
                 "features": ["points_total_pred", "roll_off_epa_l10_sum", "roll_def_epa_l10_sum",
                              "roll_off_succ_l10_sum", "roll_def_succ_l10_sum",
                              "roll_off_expl_l10_sum", "roll_def_expl_l10_sum",
                              "roll_off_npace_l10_sum", "roll_off_plays_l10_sum",
                              "roll_off_rz_td_l10_sum", "roll_def_rz_td_l10_sum",
                              "roll_off_pass_oe_l10_sum", "roll_off_sack_rate_l10_sum",
                              "wx_indoor", "rest_sum"],
                 "model_type": "ridge", "params": {"alpha": 400.0}, "first_test_season": 2022},
    },
    "nfl_game_margin_v1": {
        "name": "NFL game margin v1",
        "description": "Predict NFL home margin from Elo, opponent-adjusted matchup ratings, rolling "
                       "efficiency and turnover differentials, travel, rest and indoor context.",
        "spec": {"sport": "nfl", "target": "home_margin", "variant": "performance",
                 "features": ["elo_diff", "matchup_margin_pred", "matchup_pass_epa_diff",
                              "matchup_rush_epa_diff", "roll_off_epa_l10_diff", "roll_def_epa_l10_diff",
                              "roll_off_succ_l10_diff", "roll_def_succ_l10_diff",
                              "roll_off_expl_l10_diff", "roll_def_expl_l10_diff",
                              "roll_off_rz_td_l10_diff", "roll_def_rz_td_l10_diff",
                              "roll_off_pass_oe_l10_diff", "roll_off_sack_rate_l10_diff",
                              "roll_def_sack_rate_l10_diff", "roll_to_margin_l10_diff",
                              "rest_diff", "div_game", "travel_miles_away", "tz_shift_away_hours",
                              "wx_indoor"],
                 "model_type": "ridge", "params": {"alpha": 100.0}, "first_test_season": 2022},
    },
    "nba_player_props_lgbm": {
        "name": "NBA player points (LightGBM)",
        "description": "Predict an NBA player's points with LightGBM using recent form, minutes, per-minute "
                       "scoring rate, usage, opponent pace and defense per 100 possessions, and back-to-back rest.",
        "spec": {"sport": "nba", "target": "player_stat", "stat": "pts", "variant": "performance",
                 "features": ["pl_stat_l5", "pl_stat_l10", "pl_stat_season", "pl_min_l5", "pl_min_l10",
                              "pl_rate_per_min_l10", "pl_usg_l10", "pl_opp_pace_l10", "pl_opp_allowed_l10",
                              "pl_opp_allowed_per100_l10", "pl_home", "pl_rest_days", "pl_b2b"],
                 "model_type": "lightgbm",
                 "params": {"n_estimators": 150, "learning_rate": 0.05, "num_leaves": 15,
                            "max_depth": 4, "min_child_samples": 30},
                 "first_test_season": 2024},
    },
}


def list_presets() -> list[dict]:
    """[{id, name, description, spec}] with every spec validated now (a failing preset raises SpecError)."""
    out = []
    for key, preset in PRESETS.items():
        validate_spec(preset["spec"])
        out.append({"id": key, "name": preset["name"], "description": preset["description"],
                    "spec": dict(preset["spec"])})
    return out
