"""Sportradar NBA advanced-stat metric catalog (data only; consumed by registration and import).

Percent values are stored as fractions (0-1). The live feed (checked 2026-11-13, job 90) returns shooting
percentages as fractions but usage_pct on a 0-100 scale, so that entry carries scale=0.01.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class CatalogEntry:
    key: str
    label: str
    unit: str  # pct, ratio, per_game, rating
    entity: str  # player or team
    group: str  # player, own or opponent: which parsed block the value comes from
    section: str  # total or average
    field: str  # Sportradar attribute name
    calc: str  # direct, or per_game = total.field / total.games_played
    sample_field: str
    sample_unit: str  # games or attempts
    min_sample: int
    derived: bool
    definition: str
    scale: float = 1.0  # multiply the feed value by this to store it (0.01 turns 0-100 into 0-1)


def _e(key, label, unit, entity, group, section, field, definition, *, derived=False,
       calc="direct", sample_field="games_played", sample_unit="games", min_sample=10, scale=1.0):
    return CatalogEntry(key, label, unit, entity, group, section, field, calc, sample_field,
                        sample_unit, min_sample, derived, definition, scale)


_RIM = dict(sample_field="field_goals_at_rim_att", sample_unit="attempts", min_sample=50)
_MID = dict(sample_field="field_goals_at_midrange_att", sample_unit="attempts", min_sample=50)
_P, _O, _OPP = "player", "own", "opponent"

_ENTRIES = (
    _e("usage_pct", "Usage rate", "pct", "player", _P, "total", "usage_pct",
       "Share of team possessions used by the player while on the floor (field goal attempts, free throw trips and turnovers).", derived=True,
       scale=0.01),
    _e("ts_pct", "True shooting %", "pct", "player", _P, "total", "true_shooting_pct",
       "Points divided by 2 x (FGA + 0.44 x FTA).", derived=True),
    _e("efg_pct", "Effective FG %", "pct", "player", _P, "total", "effective_fg_pct",
       "(FGM + 0.5 x 3PM) divided by FGA.", derived=True),
    _e("ast_tov_ratio", "Assist to turnover ratio", "ratio", "player", _P, "total", "assists_turnover_ratio",
       "Assists divided by turnovers.", derived=True),
    _e("efficiency_pg", "Efficiency per game", "per_game", "player", _P, "average", "efficiency",
       "Sportradar efficiency rating per game played."),
    _e("rim_fg_pct", "FG % at the rim", "pct", "player", _P, "total", "field_goals_at_rim_pct",
       "Field goals made divided by attempted at the rim.", **_RIM),
    _e("midrange_fg_pct", "Midrange FG %", "pct", "player", _P, "total", "field_goals_at_midrange_pct",
       "Field goals made divided by attempted from midrange.", **_MID),
    _e("pts_paint_pg", "Points in the paint per game", "per_game", "player", _P, "average", "points_in_paint",
       "Points scored in the paint per game played."),
    _e("pts_fast_break_pg", "Fast break points per game", "per_game", "player", _P, "average", "fast_break_pts",
       "Fast break points scored per game played."),
    _e("pts_second_chance_pg", "Second chance points per game", "per_game", "player", _P, "average", "second_chance_pts",
       "Points scored after an offensive rebound, per game played."),
    _e("pts_off_tov_pg", "Points off turnovers per game", "per_game", "player", _P, "average", "points_off_turnovers",
       "Points scored off opponent turnovers, per game played."),
    _e("team_off_rating", "Offensive rating", "rating", "team", _O, "total", "offensive_rating",
       "Points scored per 100 possessions."),
    _e("team_def_rating", "Defensive rating", "rating", "team", _O, "total", "defensive_rating",
       "Points allowed per 100 possessions; lower is better."),
    _e("team_net_rating", "Net rating", "rating", "team", _O, "total", "net_rating",
       "Offensive rating minus defensive rating."),
    _e("team_possessions_pg", "Possessions per game", "per_game", "team", _O, "total", "possessions",
       "Team possessions divided by games played.", calc="per_game"),
    _e("team_ts_pct", "Team true shooting %", "pct", "team", _O, "total", "true_shooting_pct",
       "Team points divided by 2 x (FGA + 0.44 x FTA).", derived=True),
    _e("team_efg_pct", "Team effective FG %", "pct", "team", _O, "total", "effective_fg_pct",
       "(FGM + 0.5 x 3PM) divided by FGA for the team.", derived=True),
    _e("team_pts_paint_pg", "Team points in the paint per game", "per_game", "team", _O, "average", "points_in_paint",
       "Team points scored in the paint per game."),
    _e("team_pts_fast_break_pg", "Team fast break points per game", "per_game", "team", _O, "average", "fast_break_pts",
       "Team fast break points per game."),
    _e("team_pts_second_chance_pg", "Team second chance points per game", "per_game", "team", _O, "average", "second_chance_pts",
       "Team points after offensive rebounds, per game."),
    _e("team_pts_off_tov_pg", "Team points off turnovers per game", "per_game", "team", _O, "average", "points_off_turnovers",
       "Team points scored off opponent turnovers, per game."),
    _e("team_bench_pts_pg", "Team bench points per game", "per_game", "team", _O, "average", "bench_points",
       "Points scored by non-starters, per game."),
    _e("team_rim_fg_pct", "Team FG % at the rim", "pct", "team", _O, "total", "field_goals_at_rim_pct",
       "Team field goals made divided by attempted at the rim.", **_RIM),
    _e("team_midrange_fg_pct", "Team midrange FG %", "pct", "team", _O, "total", "field_goals_at_midrange_pct",
       "Team field goals made divided by attempted from midrange.", **_MID),
    _e("team_opp_efg_pct", "Opponent effective FG %", "pct", "team", _OPP, "total", "effective_fg_pct",
       "(FGM + 0.5 x 3PM) divided by FGA for opponents against this team.", derived=True),
    _e("team_opp_pts_paint_pg", "Opponent points in the paint per game", "per_game", "team", _OPP, "average", "points_in_paint",
       "Points in the paint allowed per game."),
    _e("team_opp_pts_fast_break_pg", "Opponent fast break points per game", "per_game", "team", _OPP, "average", "fast_break_pts",
       "Fast break points allowed per game."),
    _e("team_opp_pts_off_tov_pg", "Opponent points off turnovers per game", "per_game", "team", _OPP, "average", "points_off_turnovers",
       "Points off turnovers allowed per game."),
    _e("team_opp_rim_fg_pct", "Opponent FG % at the rim", "pct", "team", _OPP, "total", "field_goals_at_rim_pct",
       "Opponent field goals made divided by attempted at the rim.", **_RIM),
)

CATALOG: dict[str, CatalogEntry] = {e.key: e for e in _ENTRIES}

_SUFFIXED = {"PST", "PIT", "IST", "PRE"}


def period_key_for(season_year: int, season_type: str) -> str:
    """REG -> '2025'; PST/PIT/IST/PRE -> '2025:PST'."""
    st = (season_type or "").upper()
    if st == "REG":
        return str(season_year)
    if st in _SUFFIXED:
        return f"{season_year}:{st}"
    raise ValueError(f"unknown season_type {season_type!r}")
