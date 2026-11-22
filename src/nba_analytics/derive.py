"""Pure NBA fallback formulas ("calc v2"): no session, no I/O, no network.

These are the standard public (Basketball-Reference style) estimates. They are used when
stats.nba.com is unavailable, and the result is always labelled with CALC_VERSION so a reader can
tell our own calculation from the official one.

Rules every function follows:
- A ratio whose denominator is 0, None or not finite returns None, never 0 (D-02, D-04, D-05).
  0.0 is returned only when the numerator is a true 0 over a positive denominator.
- A None input returns None. A missing counter is "unknown", not "zero".
- Season and window values are POOLED: add the numerators and the denominators over all games,
  then divide once (``pooled_ratio``). A season TS% is total points over total shooting
  attempts, not the mean of 82 game percentages.

Calc v2 (this module) differs from v1 in two places, both found by checking our 2025-26 values
against stats.nba.com for all 30 teams (plan 14-09):
- Possessions use the rebound-weighted estimate (below) instead of FGA - OREB + TOV + 0.44 FTA.
  The simple estimate ran about 1.2% above the official count, which pushed OFF/DEF rating about
  1.2 points low and PACE about 1.1 high. The weighted one is within 0.65 of official on all 30.
- A TEAM turnover rate is total turnovers per possession (``team_tov_rate``). The official
  TM_TOV_PCT / OPP_TOV_PCT is TOV / POSS, and its TOV counts team turnovers. v1's
  TOV / (FGA + 0.44 FTA + TOV) with ESPN's typed ``turnovers`` ran 0.022 low on all 30 teams.
  The per-PLAYER ``tov_rate`` is unchanged (player TOV% has no possession count).

Open question A (team turnovers), answered: ESPN's typed team ``turnovers`` excludes team
turnovers (shot-clock violations and the like); ``totalTurnovers`` = ``turnovers`` + ``teamTurnovers``
is the official count. The rollup now stores ``totalTurnovers`` in the team ``tov`` counter, and
falls back to the typed count only when a box score has no ``totalTurnovers``.
"""
from __future__ import annotations

import math
from typing import Iterable, Optional

CALC_VERSION = 2

# Roughly 44% of free-throw attempts end a possession: and-ones, technicals and flagrants do not
# end one, and a two-shot trip ends it only once. 0.44 is the long-standing league-wide estimate.
FT_POSSESSION_WEIGHT = 0.44
# Weight on the missed-shot term of the rebound-weighted possession estimate. 1.07 is the published
# value (an offensive rebound does not always end up a new possession). With the 0.44 free-throw
# weight above it matched stats.nba.com POSS with a mean offset of +2.5 possessions on ~8,200 per team.
MISS_REBOUND_WEIGHT = 1.07
REGULATION_MINUTES = 240  # 5 players x 48 minutes
OVERTIME_MINUTES = 25  # 5 players x 5 minutes


def _num(value) -> Optional[float]:
    """float(value) when it is a real finite number, else None (bools are not numbers here)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def safe_div(num, den) -> Optional[float]:
    """num / den, or None when either is missing or the denominator is zero / not finite."""
    n, d = _num(num), _num(den)
    if n is None or d is None or d == 0:
        return None
    return n / d


def team_possessions(fga, fgm, fta, oreb, opp_dreb, tov) -> Optional[float]:
    """One team's possession estimate (calc v2, rebound-weighted).

    poss = FGA + 0.44 x FTA - 1.07 x OREB / (OREB + opponent DREB) x (FGA - FGM) + TOV

    A possession ends in a shot, a turnover or free throws. A missed shot gives the ball back only
    when the shooter's team gets the rebound, so the missed shots are scaled by the share of
    rebounds that team won (OREB / (OREB + opponent DREB)). ``tov`` is total turnovers, team
    turnovers included. A zero rebound total or any missing counter returns None.
    """
    parts = [_num(fga), _num(fgm), _num(fta), _num(oreb), _num(opp_dreb), _num(tov)]
    if any(p is None for p in parts):
        return None
    f, m, ft, o, d, t = parts
    share = safe_div(o, o + d)
    if share is None:
        return None
    return f + FT_POSSESSION_WEIGHT * ft - MISS_REBOUND_WEIGHT * share * (f - m) + t


def game_possessions(own_poss, opp_poss) -> Optional[float]:
    """Average of the two teams' estimates; both rows of a game store this one number.

    The two teams in a game have almost the same possession count, so one shared value keeps
    off_rating, def_rating and net_rating consistent (net = off - def exactly).
    """
    own, opp = _num(own_poss), _num(opp_poss)
    if own is None or opp is None:
        return None
    return (own + opp) / 2


def team_minutes(player_minute_sum) -> tuple[int, int]:
    """Return (team_min, ot_periods) from the sum of the players' minutes.

    ESPN minutes are whole numbers, so the five-on-court total drifts a few minutes from 240
    (within +/-6 for 99.9% of 11,038 checked team-games). Round to the nearest 25-minute
    overtime block instead of trusting the raw sum. A missing sum is treated as regulation.
    """
    total = _num(player_minute_sum)
    if total is None:
        return REGULATION_MINUTES, 0
    ot = max(0, round((total - REGULATION_MINUTES) / OVERTIME_MINUTES))
    return REGULATION_MINUTES + OVERTIME_MINUTES * ot, ot


def ts_pct(pts, fga, fta) -> Optional[float]:
    """True shooting: points per scoring attempt (a free throw trip counts 0.44 of an attempt)."""
    f, ft = _num(fga), _num(fta)
    if f is None or ft is None:
        return None
    return safe_div(pts, 2 * (f + FT_POSSESSION_WEIGHT * ft))


def efg_pct(fgm, fg3m, fga) -> Optional[float]:
    """Effective FG%: a made three is worth 1.5 made twos, so add half a make per three."""
    m, m3 = _num(fgm), _num(fg3m)
    if m is None or m3 is None:
        return None
    return safe_div(m + 0.5 * m3, fga)


def tov_rate(tov, fga, fta) -> Optional[float]:
    """Turnovers per 100 plays ending in a shot, free throws or a turnover (as a fraction)."""
    f, ft, t = _num(fga), _num(fta), _num(tov)
    if f is None or ft is None or t is None:
        return None
    return safe_div(t, f + FT_POSSESSION_WEIGHT * ft + t)


def team_tov_rate(tov, poss) -> Optional[float]:
    """Team turnover rate as a fraction: total turnovers per possession (official TM_TOV_PCT)."""
    return safe_div(tov, poss)


def usage_parts(fga, fta, tov, minutes, team_min, team_fga, team_fta, team_tov):
    """(numerator, denominator) of usage for ONE game, so pooled callers can sum both.

    usage = player plays x (team minutes / 5) / (player minutes x team plays), where a "play" is
    FGA + 0.44 x FTA + TOV. Returns (None, None) when anything is missing or the denominator is
    not positive (zero minutes, no team plays).
    """
    vals = [_num(v) for v in (fga, fta, tov, minutes, team_min, team_fga, team_fta, team_tov)]
    if any(v is None for v in vals):
        return None, None
    f, ft, t, mins, tmin, tf, tft, tt = vals
    den = mins * (tf + FT_POSSESSION_WEIGHT * tft + tt)
    if mins <= 0 or den <= 0:
        return None, None
    return (f + FT_POSSESSION_WEIGHT * ft + t) * (tmin / 5), den


def usage_pct(fga, fta, tov, minutes, team_min, team_fga, team_fta, team_tov) -> Optional[float]:
    """Share of the team's plays used while on the floor, stored and returned as a fraction."""
    num, den = usage_parts(fga, fta, tov, minutes, team_min, team_fga, team_fta, team_tov)
    return safe_div(num, den)


def ast_rate_parts(ast, minutes, team_min, team_fgm, fgm):
    """(numerator, denominator) of assist rate for ONE game.

    assist rate = AST / (teammate field goals made while the player was on the floor). The
    teammate makes are estimated as (player minutes / (team minutes / 5)) x team FGM - own FGM.
    A non-positive estimate is meaningless, so it returns (None, None).
    """
    vals = [_num(v) for v in (ast, minutes, team_min, team_fgm, fgm)]
    if any(v is None for v in vals):
        return None, None
    a, mins, tmin, tfgm, m = vals
    if mins <= 0 or tmin <= 0:
        return None, None
    den = (mins / (tmin / 5)) * tfgm - m
    if den <= 0:
        return None, None
    return a, den


def ast_rate(ast, minutes, team_min, team_fgm, fgm) -> Optional[float]:
    num, den = ast_rate_parts(ast, minutes, team_min, team_fgm, fgm)
    return safe_div(num, den)


def pooled_ratio(parts: Iterable[tuple]) -> Optional[float]:
    """Sum numerators and denominators over games, then divide once; skips (None, None) games."""
    num_sum = den_sum = 0.0
    seen = False
    for num, den in parts:
        n, d = _num(num), _num(den)
        if n is None or d is None:
            continue
        num_sum += n
        den_sum += d
        seen = True
    return safe_div(num_sum, den_sum) if seen else None


def off_rating(pts, poss) -> Optional[float]:
    """Points scored per 100 possessions."""
    p = _num(pts)
    return None if p is None else safe_div(100 * p, poss)


def def_rating(opp_pts, poss) -> Optional[float]:
    """Points allowed per 100 possessions (same possession number as off_rating)."""
    p = _num(opp_pts)
    return None if p is None else safe_div(100 * p, poss)


def net_rating(off, dfn) -> Optional[float]:
    o, d = _num(off), _num(dfn)
    return None if o is None or d is None else o - d


def pace(poss, team_min) -> Optional[float]:
    """Possessions per 48 minutes: scales a game of any length (overtime) to regulation."""
    p, tm = _num(poss), _num(team_min)
    if p is None or tm is None:
        return None
    return safe_div(48 * p, tm / 5)
