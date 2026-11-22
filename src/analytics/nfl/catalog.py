"""Presentation catalog for the Phase 12 NFL metrics (one row per metric key).

Direction, number format, windows and sample floors live here so the API and UI never branch
per metric. Every key is also a registered MetricDefinition (src/analytics/metrics/nfl_advanced.py).

Phase 12.1 adds 45 team tendency metrics (pace, calling, passing, outcomes). FTN-derived metrics
are blitz rate, play-action, screen, RPO and pass rushers (D-09); no-huddle is pbp (2016+). FTN has
no QB hurry field and participation data is only published after the season, so no pressure metric
is defined.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

GROUPS = ("efficiency", "passing", "receiving", "ngs", "charting", "pace", "calling",
          "outcomes", "volume")
DIRECTIONS = ("higher_better", "lower_better", "descriptive")
FORMATS = ("epa", "rate", "cpoe", "yd", "decimal", "sec", "yd_att", "per_game", "sec1", "share",
           "pts", "decimal1")
PERIODS = ("season", "l5", "l10")
ALL_PERIODS = PERIODS
SEASON_ONLY = ("season",)
SEASON_L10 = ("season", "l10")

first_ftn_season = 2022
first_ryoe_season = 2018


@dataclass(frozen=True)
class CatalogEntry:
    key: str
    group: str
    label: str
    direction: str
    format: str
    unit: str
    n_unit: tuple[str, str]  # singular, plural
    periods: tuple[str, ...]
    role: str  # dropback|rush|target|published|ngs|team_off|team_def
    entity: str  # player|team
    position_groups: tuple[str, ...]  # QB, RB, REC
    season_floor: int | None
    cohort_unit: str
    source_kind: str  # pbp|published|ngs|ftn


_DROPBACK = ("dropback", "dropbacks")
_RUSH = ("rush", "rushes")
_TARGET = ("target", "targets")
_ATTEMPT = ("attempt", "attempts")
_RECEPTION = ("reception", "receptions")
_CARRY = ("carry", "carries")
_PLAY = ("play", "plays")
_GAME = ("game", "games")
_DECISION = ("decision", "decisions")
_TRIP = ("trip", "trips")


def _e(key, group, label, direction, fmt, unit, n_unit, periods, role, entity, pos, floor, cohort, kind):
    return CatalogEntry(key, group, label, direction, fmt, unit, n_unit, periods, role, entity, pos, floor, cohort, kind)


def _t(key, group, label, direction, fmt, unit, n_unit, periods, side, kind="pbp"):
    return _e(key, group, label, direction, fmt, unit, n_unit, periods, "team_" + side, "team", (), None,
              "teams", kind)


_ROWS = (
    _e("epa_per_dropback", "efficiency", "EPA per dropback", "higher_better", "epa", "EPA/dropback",
       _DROPBACK, ALL_PERIODS, "dropback", "player", ("QB",), 100, "QBs", "pbp"),
    _e("success_rate_dropback", "efficiency", "Success rate on dropbacks", "higher_better", "rate", "%",
       _DROPBACK, ALL_PERIODS, "dropback", "player", ("QB",), 100, "QBs", "pbp"),
    _e("cpoe", "passing", "CPOE", "higher_better", "cpoe", "pts",
       _ATTEMPT, ALL_PERIODS, "dropback", "player", ("QB",), 100, "QBs", "pbp"),
    _e("adot", "passing", "Average depth of target", "descriptive", "yd", "yd",
       _ATTEMPT, ALL_PERIODS, "dropback", "player", ("QB",), 100, "QBs", "pbp"),
    _e("epa_per_rush", "efficiency", "EPA per rush", "higher_better", "epa", "EPA/rush",
       _RUSH, ALL_PERIODS, "rush", "player", ("RB",), 50, "running backs", "pbp"),
    _e("success_rate_rush", "efficiency", "Success rate on rushes", "higher_better", "rate", "%",
       _RUSH, ALL_PERIODS, "rush", "player", ("RB",), 50, "running backs", "pbp"),
    _e("epa_per_target", "efficiency", "EPA per target", "higher_better", "epa", "EPA/target",
       _TARGET, ALL_PERIODS, "target", "player", ("REC",), 40, "receivers", "pbp"),
    _e("success_rate_target", "efficiency", "Success rate on targets", "higher_better", "rate", "%",
       _TARGET, ALL_PERIODS, "target", "player", ("REC",), 40, "receivers", "pbp"),
    _e("target_share", "receiving", "Target share", "higher_better", "rate", "%",
       _TARGET, SEASON_ONLY, "published", "player", ("REC",), 40, "receivers", "published"),
    _e("air_yards_share", "receiving", "Air-yards share", "descriptive", "rate", "%",
       _TARGET, SEASON_ONLY, "published", "player", ("REC",), 40, "receivers", "published"),
    _e("wopr", "receiving", "WOPR", "higher_better", "decimal", "WOPR",
       _TARGET, SEASON_ONLY, "published", "player", ("REC",), 40, "receivers", "published"),
    _e("ngs_time_to_throw", "ngs", "Time to throw", "descriptive", "sec", "s",
       _ATTEMPT, SEASON_ONLY, "ngs", "player", ("QB",), None, "qualified players", "ngs"),
    _e("ngs_separation", "ngs", "Separation", "higher_better", "yd", "yd",
       _TARGET, SEASON_ONLY, "ngs", "player", ("REC",), None, "qualified players", "ngs"),
    _e("ngs_yac_above_expectation", "ngs", "YAC above expectation", "higher_better", "yd", "yd",
       _RECEPTION, SEASON_ONLY, "ngs", "player", ("REC",), None, "qualified players", "ngs"),
    _e("ngs_ryoe_per_att", "ngs", "Rushing yards over expected per attempt", "higher_better", "yd_att", "yd/att",
       _CARRY, SEASON_ONLY, "ngs", "player", ("RB",), None, "qualified players", "ngs"),
    _e("team_off_epa_per_play", "efficiency", "Offense EPA per play", "higher_better", "epa", "EPA/play",
       _PLAY, ALL_PERIODS, "team_off", "team", (), None, "teams", "pbp"),
    _e("team_off_success_rate", "efficiency", "Offense success rate", "higher_better", "rate", "%",
       _PLAY, ALL_PERIODS, "team_off", "team", (), None, "teams", "pbp"),
    _e("team_def_epa_per_play_allowed", "efficiency", "Defense EPA per play allowed", "lower_better", "epa",
       "EPA/play", _PLAY, ALL_PERIODS, "team_def", "team", (), None, "teams", "pbp"),
    _e("team_def_success_rate_allowed", "efficiency", "Defense success rate allowed", "lower_better", "rate", "%",
       _PLAY, ALL_PERIODS, "team_def", "team", (), None, "teams", "pbp"),
    _e("team_def_blitz_rate", "charting", "Blitz rate", "descriptive", "rate", "%",
       _DROPBACK, ALL_PERIODS, "team_def", "team", (), None, "teams", "ftn"),
)

_PACE_ROWS = (
    _t("team_off_plays_pg", "pace", "Plays per game", "descriptive", "per_game", "plays/game",
       _GAME, ALL_PERIODS, "off"),
    _t("team_def_plays_pg_faced", "pace", "Plays faced per game", "descriptive", "per_game", "plays/game",
       _GAME, ALL_PERIODS, "def"),
    _t("team_off_pass_att_pg", "pace", "Pass attempts per game", "descriptive", "per_game", "att/game",
       _GAME, ALL_PERIODS, "off"),
    _t("team_def_pass_att_pg_faced", "pace", "Pass attempts faced per game", "descriptive", "per_game",
       "att/game", _GAME, ALL_PERIODS, "def"),
    _t("team_off_rush_att_pg", "pace", "Rush attempts per game", "descriptive", "per_game", "att/game",
       _GAME, ALL_PERIODS, "off"),
    _t("team_def_rush_att_pg_faced", "pace", "Rush attempts faced per game", "descriptive", "per_game",
       "att/game", _GAME, ALL_PERIODS, "def"),
    _t("team_off_dropbacks_pg", "pace", "Dropbacks per game", "descriptive", "per_game", "dropbacks/game",
       _GAME, ALL_PERIODS, "off"),
    _t("team_def_dropbacks_pg_faced", "pace", "Dropbacks faced per game", "descriptive", "per_game",
       "dropbacks/game", _GAME, ALL_PERIODS, "def"),
    _t("team_off_pace", "pace", "Seconds per play", "descriptive", "sec1", "s", _PLAY, ALL_PERIODS, "off"),
    _t("team_off_pace_neutral", "pace", "Seconds per play (neutral)", "descriptive", "sec1", "s",
       _PLAY, ALL_PERIODS, "off"),
)
_CALLING_ROWS = (
    _t("team_off_pass_rate", "calling", "Pass rate", "descriptive", "share", "%", _PLAY, ALL_PERIODS, "off"),
    _t("team_def_pass_rate_faced", "calling", "Pass rate faced", "descriptive", "share", "%",
       _PLAY, ALL_PERIODS, "def"),
    _t("team_off_proe", "calling", "PROE", "descriptive", "pts", "pts", _PLAY, ALL_PERIODS, "off"),
    _t("team_off_early_down_pass_rate", "calling", "Early-down pass rate", "descriptive", "share", "%",
       _PLAY, ALL_PERIODS, "off"),
    _t("team_def_early_down_pass_rate_faced", "calling", "Early-down pass rate faced", "descriptive",
       "share", "%", _PLAY, ALL_PERIODS, "def"),
    _t("team_off_neutral_pass_rate", "calling", "Neutral-situation pass rate", "descriptive", "share", "%",
       _PLAY, ALL_PERIODS, "off"),
    _t("team_def_neutral_pass_rate_faced", "calling", "Neutral-situation pass rate faced", "descriptive",
       "share", "%", _PLAY, ALL_PERIODS, "def"),
    _t("team_off_fourth_down_go_rate", "calling", "4th-down go rate", "descriptive", "share", "%",
       _DECISION, SEASON_L10, "off"),
)
_PASSING_ROWS = (
    _t("team_off_adot", "passing", "aDOT", "descriptive", "yd", "yd", _ATTEMPT, ALL_PERIODS, "off"),
    _t("team_def_adot_faced", "passing", "aDOT faced", "descriptive", "yd", "yd", _ATTEMPT, ALL_PERIODS, "def"),
    _t("team_off_deep_pass_rate", "passing", "Deep-pass rate (20+ air yards)", "descriptive", "share", "%",
       _ATTEMPT, ALL_PERIODS, "off"),
    _t("team_def_deep_pass_rate_faced", "passing", "Deep-pass rate faced", "descriptive", "share", "%",
       _ATTEMPT, ALL_PERIODS, "def"),
    _t("team_off_shotgun_rate", "passing", "Shotgun %", "descriptive", "share", "%", _PLAY, ALL_PERIODS, "off"),
    _t("team_off_play_action_rate", "passing", "Play-action %", "descriptive", "share", "%",
       _DROPBACK, ALL_PERIODS, "off", "ftn"),
    _t("team_def_play_action_rate_faced", "passing", "Play-action % faced", "descriptive", "share", "%",
       _DROPBACK, ALL_PERIODS, "def", "ftn"),
    _t("team_off_screen_rate", "passing", "Screen %", "descriptive", "share", "%",
       _DROPBACK, ALL_PERIODS, "off", "ftn"),
    _t("team_def_screen_rate_faced", "passing", "Screen % faced", "descriptive", "share", "%",
       _DROPBACK, ALL_PERIODS, "def", "ftn"),
    _t("team_off_rpo_rate", "passing", "RPO %", "descriptive", "share", "%", _PLAY, ALL_PERIODS, "off", "ftn"),
    _t("team_def_rpo_rate_faced", "passing", "RPO % faced", "descriptive", "share", "%",
       _PLAY, ALL_PERIODS, "def", "ftn"),
    _t("team_off_no_huddle_rate", "passing", "No-huddle %", "descriptive", "share", "%",
       _PLAY, ALL_PERIODS, "off"),
)
_OUTCOMES_ROWS = (
    _t("team_off_yards_per_play", "outcomes", "Yards per play", "higher_better", "yd", "yd",
       _PLAY, ALL_PERIODS, "off"),
    _t("team_def_yards_per_play_allowed", "outcomes", "Yards per play allowed", "lower_better", "yd", "yd",
       _PLAY, ALL_PERIODS, "def"),
    _t("team_off_explosive_rate", "outcomes", "Explosive-play rate", "higher_better", "share", "%",
       _PLAY, ALL_PERIODS, "off"),
    _t("team_def_explosive_rate_allowed", "outcomes", "Explosive-play rate allowed", "lower_better", "share",
       "%", _PLAY, ALL_PERIODS, "def"),
    _t("team_off_sack_rate", "outcomes", "Sack rate", "descriptive", "share", "%",
       _DROPBACK, ALL_PERIODS, "off"),
    _t("team_def_sack_rate", "outcomes", "Sack rate generated", "higher_better", "share", "%",
       _DROPBACK, ALL_PERIODS, "def"),
    _t("team_off_scramble_rate", "outcomes", "Scramble rate", "descriptive", "share", "%",
       _DROPBACK, ALL_PERIODS, "off"),
    _t("team_def_scramble_rate_faced", "outcomes", "Scramble rate faced", "descriptive", "share", "%",
       _DROPBACK, ALL_PERIODS, "def"),
    _t("team_off_turnover_rate", "outcomes", "Turnover rate", "lower_better", "share", "%",
       _PLAY, ALL_PERIODS, "off"),
    _t("team_def_takeaway_rate", "outcomes", "Takeaway rate", "higher_better", "share", "%",
       _PLAY, ALL_PERIODS, "def"),
    _t("team_off_third_down_rate", "outcomes", "3rd-down conversion rate", "higher_better", "share", "%",
       _ATTEMPT, ALL_PERIODS, "off"),
    _t("team_def_third_down_rate_allowed", "outcomes", "3rd-down conversion rate allowed", "lower_better",
       "share", "%", _ATTEMPT, ALL_PERIODS, "def"),
    _t("team_off_red_zone_td_rate", "outcomes", "Red-zone TD rate", "higher_better", "share", "%",
       _TRIP, SEASON_L10, "off"),
    _t("team_def_red_zone_td_rate_allowed", "outcomes", "Red-zone TD rate allowed", "lower_better", "share",
       "%", _TRIP, SEASON_L10, "def"),
    _t("team_def_pass_rushers", "outcomes", "Pass rushers per dropback", "descriptive", "decimal1",
       "rushers", _DROPBACK, ALL_PERIODS, "def", "ftn"),
)
_ROWS = _ROWS + _PACE_ROWS + _CALLING_ROWS + _PASSING_ROWS + _OUTCOMES_ROWS

_ROWS += (
    _e("vol_qb_pass_att_pg", "volume", "Pass attempts per game", "descriptive", "per_game", "att/game",
       _ATTEMPT, ALL_PERIODS, "published", "player", ("QB",), 100, "QBs", "published"),
    _e("vol_qb_pass_yds_pg", "volume", "Passing yards per game", "higher_better", "per_game", "yd/game",
       _ATTEMPT, ALL_PERIODS, "published", "player", ("QB",), 100, "QBs", "published"),
    _e("vol_qb_pass_td_pg", "volume", "Passing TDs per game", "higher_better", "per_game", "TD/game",
       _ATTEMPT, ALL_PERIODS, "published", "player", ("QB",), 100, "QBs", "published"),
    _e("vol_rb_carries_pg", "volume", "Carries per game", "descriptive", "per_game", "carries/game",
       _CARRY, ALL_PERIODS, "published", "player", ("RB",), 50, "running backs", "published"),
    _e("vol_rb_rush_yds_pg", "volume", "Rushing yards per game", "higher_better", "per_game", "yd/game",
       _CARRY, ALL_PERIODS, "published", "player", ("RB",), 50, "running backs", "published"),
    _e("vol_rb_targets_pg", "volume", "Targets per game", "descriptive", "per_game", "targets/game",
       _TARGET, ALL_PERIODS, "published", "player", ("RB",), 20, "running backs", "published"),
    _e("vol_rec_targets_pg", "volume", "Targets per game", "descriptive", "per_game", "targets/game",
       _TARGET, ALL_PERIODS, "published", "player", ("REC",), 40, "receivers", "published"),
    _e("vol_rec_receptions_pg", "volume", "Receptions per game", "descriptive", "per_game", "rec/game",
       _TARGET, ALL_PERIODS, "published", "player", ("REC",), 40, "receivers", "published"),
    _e("vol_rec_rec_yds_pg", "volume", "Receiving yards per game", "higher_better", "per_game", "yd/game",
       _TARGET, ALL_PERIODS, "published", "player", ("REC",), 40, "receivers", "published"),
    _e("vol_rec_air_yds_pg", "volume", "Air yards per game", "descriptive", "per_game", "yd/game",
       _TARGET, ALL_PERIODS, "published", "player", ("REC",), 40, "receivers", "published"),
)

CATALOG: dict[str, CatalogEntry] = {row.key: row for row in _ROWS}


def floor_for(key: str, window: str) -> int | None:
    """Minimum sample for a window (A-14): season F, L10 max(10, ceil(0.4F)), L5 max(10, ceil(0.2F))."""
    floor = CATALOG[key].season_floor
    if floor is None:
        return None
    if window == "season":
        return floor
    if window == "l10":
        return max(10, math.ceil(0.4 * floor))
    if window == "l5":
        return max(10, math.ceil(0.2 * floor))
    raise ValueError(f"unknown window {window!r}")
