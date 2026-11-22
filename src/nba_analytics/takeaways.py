"""One-sentence takeaways for the NBA Advanced views (UI-SPEC templates T1, T3, T4, T5, TS1).

Pure functions and stdlib only: no database, no network. Every sentence reports a published or
aggregated value; none describes a prediction. Each builder returns None when a needed input is
None, so the API can simply leave that line out.

Learner note: the percentile and delta wording lives here (not in the browser) so the API and the
page can never disagree about how a number is phrased. Ordinals follow the frontend `ordinal`
helper: 1st, 2nd, 3rd, 4th, 11th, 12th, 13th, 21st, 92nd, 101st, 111th, 113th.

`window_k` is the real game count of a non-Season window (None means the whole season).
Percentages are fractions (0.612) and deltas are fraction points (0.062 is 6.2 points).
"""

from __future__ import annotations

import math
from typing import Optional

from src.analytics.nfl.windows import standardise

N_TEAMS = 30  # the denominator of every team rank ("8th of 30")
IN_LINE_POINTS = 1.0  # T3: a recent-versus-season gap under this many points reads as "in line"
MIN_ZONE_ATTEMPTS = 20  # TS1: a zone needs this many attempts to be called "best" by delta

# ------------------------------------------------------------------ small formatting helpers


def ordinal(n) -> str:
    """1 -> 1st, 11 -> 11th, 92 -> 92nd, 113 -> 113th (same rule as the frontend helper)."""
    i = int(math.floor(float(n) + 0.5))
    if 11 <= i % 100 <= 13:
        return f"{i}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(i % 10, "th")
    return f"{i}{suffix}"


def possessive(name: str) -> str:
    """Celtics -> Celtics', Heat -> Heat's. Templates use the plain name; this is for callers that need it."""
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def window_phrase(window_k: Optional[int]) -> str:
    """' over the last 5 games' / ' over the last game'; empty for the whole season."""
    if window_k is None:
        return ""
    return " over the last game" if int(window_k) == 1 else f" over the last {int(window_k)} games"


def fmt_pct(value, decimals: int = 1) -> Optional[str]:
    """0.612 -> '61.2%'. None stays None."""
    if value is None:
        return None
    return f"{float(value) * 100:.{decimals}f}%"


def fmt_delta_pct(delta, decimals: int = 1) -> Optional[str]:
    """Signed gap in percentage points from a fraction gap: 0.062 -> '+6.2%', -0.011 -> '-1.1%'."""
    if delta is None:
        return None
    points = round(float(delta) * 100, decimals)
    if points == 0:
        return f"{0:.{decimals}f}%"  # no '+0.0%' or '-0.0%'
    return f"{points:+.{decimals}f}%"


def fmt_delta_pts(delta, decimals: int = 1, *, signed: bool = True) -> Optional[str]:
    """Signed gap in rating points: 3.14 -> '+3.1'. With signed=False the size only: '3.1'."""
    if delta is None:
        return None
    size = round(abs(float(delta)), decimals)
    if not signed:
        return f"{size:.{decimals}f}"
    return f"+{size:.{decimals}f}" if float(delta) >= 0 else f"-{size:.{decimals}f}"


def _percentile_int(p) -> Optional[int]:
    return None if p is None else int(math.floor(float(p) + 0.5))


# ------------------------------------------------------------------ T1 percentile takeaway


def t1(percentile, cohort_word_plural: str, cohort_word_singular: str, descriptive: bool = False,
       window_k: Optional[int] = None, *, metric_label: str = "true shooting",
       descriptive_phrase: str = "possessions") -> Optional[str]:
    """Percentile takeaway above the percentile bars.

    Bands (p is the percentile, higher is better): p >= 90 top; 60 <= p < 90 above; 40 <= p < 60 near;
    10 < p < 40 below; p <= 10 bottom. A descriptive metric (usage) has no better or worse, so it
    only says how many peers the player is above or below.
    """
    p = _percentile_int(percentile)
    if p is None:
        return None
    p = max(0, min(100, p))
    win = window_phrase(window_k)
    plural, singular = cohort_word_plural, cohort_word_singular
    if descriptive:
        if p >= 50:
            return f"Uses more {descriptive_phrase} than {max(1, p)}% of {plural}{win}."
        return f"Uses fewer {descriptive_phrase} than {max(1, 100 - p)}% of {plural}{win}."
    if p >= 90:
        return f"Top {max(1, 100 - p)}% of {plural} in {metric_label}{win}."
    if p >= 60:
        return f"Above the {singular} average in {metric_label} ({ordinal(p)} percentile){win}."
    if p >= 40:
        return f"Near the {singular} average in {metric_label}{win}."
    if p > 10:
        return f"Below the {singular} average in {metric_label} ({ordinal(p)} percentile){win}."
    return f"Bottom {max(1, p)}% of {plural} in {metric_label}{win}."


# ------------------------------------------------------------------ T3 recent form versus the season


def t3(window_value, season_value, k, *, metric_label: str = "true shooting") -> Optional[str]:
    """Recent games against the season, both from the same per-game series (fractions).

    In line when the gap is under 1.0 percentage point; 'Last game:' when k is 1.
    """
    if window_value is None or season_value is None or k is None or int(k) < 1:
        return None
    head = "Last game" if int(k) == 1 else f"Last {int(k)} games"
    now, base = fmt_pct(window_value), fmt_pct(season_value)
    gap_points = round(abs(float(window_value) - float(season_value)) * 100, 6)
    if gap_points < IN_LINE_POINTS:
        return f"{head}: {now} {metric_label}, in line with the season."
    word = "up" if float(window_value) > float(season_value) else "down"
    return f"{head}: {now} {metric_label}, {word} from {base} for the season."


# ------------------------------------------------------------------ T4 team tendency takeaway

# metric key -> (side word, label used in the sentence, unit kind). Pace has no better or worse,
# so it has no entry and t4 returns None for it.
TEAM_T4 = {
    "team_off_rating": ("offense", "offensive rating", "pts"),
    "team_def_rating": ("defense", "defensive rating allowed", "pts"),
    "team_net_rating": (None, "net rating", "pts"),
    "team_efg_pct": ("offense", "effective field goal percentage", "pct"),
    "team_tov_rate": ("offense", "turnover rate", "pct"),
    "team_opp_efg_pct": ("defense", "opponent effective field goal percentage allowed", "pct"),
    "team_opp_tov_rate": ("defense", "opponent turnover rate forced", "pct"),
}


def t4(team_name: str, metric_kind: str, rank, delta, direction: str,
       window_k: Optional[int] = None) -> Optional[str]:
    """Team tendency takeaway for the largest-gap metric.

    metric_kind is the metric key (team_off_rating, team_def_rating, ...). `direction` is
    'better' or 'worse' than the league average, already oriented by the caller (a defensive
    rating below the league mean is 'better'); `delta` is the size of the gap and its sign is ignored.
    """
    if team_name is None or rank is None or delta is None or direction is None:
        return None
    entry = TEAM_T4.get(metric_kind)
    if entry is None:
        return None
    if direction not in ("better", "worse"):
        raise ValueError("direction must be 'better' or 'worse'")
    side, label, unit = entry
    subject = f"{team_name} {side} is" if side else f"{team_name} are"
    if unit == "pts":
        size = fmt_delta_pts(delta, signed=False)
        gap = f"+{size} pts per 100 possessions better" if direction == "better" \
            else f"{size} pts per 100 possessions worse"
    else:
        size = fmt_delta_pct(abs(float(delta)))
        size = size.lstrip("+-")
        gap = f"+{size} better" if direction == "better" else f"{size} worse"
    return (f"{subject} {ordinal(rank)} of {N_TEAMS} in {label}, {gap} than the league average"
            f"{window_phrase(window_k)}.")


# ------------------------------------------------------------------ T5 quadrant takeaway

_CORNERS = {
    (True, True): "strong offense, strong defense",
    (True, False): "strong offense, weak defense",
    (False, True): "strong defense, weak offense",
    (False, False): "weak offense, weak defense",
}


def t5(team_name: str, off_rank, def_rank, *, off_strong: Optional[bool] = None,
       def_strong: Optional[bool] = None) -> Optional[str]:
    """Quadrant takeaway: which corner the page team sits in, with its two ranks.

    By default a team is strong on a side when it ranks in the top half of the league (15th or
    better). The caller can pass off_strong / def_strong when the corner is decided by the
    league-average crosshair instead of the rank.
    """
    if team_name is None or off_rank is None or def_rank is None:
        return None
    half = N_TEAMS // 2
    off_ok = int(off_rank) <= half if off_strong is None else bool(off_strong)
    def_ok = int(def_rank) <= half if def_strong is None else bool(def_strong)
    return (f"{team_name} sit in the {_CORNERS[(off_ok, def_ok)]} corner: {ordinal(off_rank)} on offense, "
            f"{ordinal(def_rank)} on defense.")


# ------------------------------------------------------------------ TS1 shot takeaway

# Team sentences read "Celtics shoot 36.9% from above the break", so each zone needs a phrase that
# follows "from". The player sentence uses the zone name exactly as the table shows it.
ZONE_PHRASES = {
    "Restricted Area": "the restricted area",
    "In The Paint (Non-RA)": "the paint outside the restricted area",
    "Mid-Range": "mid-range",
    "Left Corner 3": "the left corner",
    "Right Corner 3": "the right corner",
    "Above the Break 3": "above the break",
    "Backcourt": "the backcourt",
}


def ts1(zone: str, pct, delta, name: Optional[str] = None, team: bool = False) -> Optional[str]:
    """Shot takeaway above the zone table.

    Player: 'Best shooting zone: Above the Break 3, 38.1% (+6.2% vs league).'
    Team:   'Celtics shoot 36.9% from above the break, +1.4% vs league.'
    """
    if zone is None or pct is None or delta is None:
        return None
    pct_text, delta_text = fmt_pct(pct), fmt_delta_pct(delta)
    if team:
        if not name:
            return None
        phrase = ZONE_PHRASES.get(zone, str(zone).lower())
        return f"{name} shoot {pct_text} from {phrase}, {delta_text} vs league."
    return f"Best shooting zone: {zone}, {pct_text} ({delta_text} vs league)."


def pick_best_zone(zones, *, team: bool = False) -> Optional[dict]:
    """The zone row that feeds TS1.

    Player: the best delta among zones with at least MIN_ZONE_ATTEMPTS attempts, else the zone with
    the most attempts. Team: the largest attempts-weighted delta (delta times attempts), so a big
    zone with a clear gap beats a tiny zone with a large one. Ties keep the earlier row.
    Rows need `fga`, `pct` and `delta`; rows missing those are ignored.
    """
    rows = [z for z in (zones or []) if z.get("fga") and z.get("pct") is not None and z.get("delta") is not None]
    if not rows:
        return None
    if team:
        key = lambda z: z["delta"] * z["fga"]  # noqa: E731
        best = rows[0]
        for z in rows[1:]:
            if key(z) > key(best):
                best = z
        return best
    pool = [z for z in rows if z["fga"] >= MIN_ZONE_ATTEMPTS]
    if pool:
        best = pool[0]
        for z in pool[1:]:
            if z["delta"] > best["delta"]:
                best = z
        return best
    best = rows[0]
    for z in rows[1:]:
        if z["fga"] > best["fga"]:
            best = z
    return best


# ------------------------------------------------------------------ choosing the metric for a takeaway


def pick_takeaway_metric(rows) -> Optional[dict]:
    """The directional team row with the largest absolute standardised gap from the league mean.

    Each row carries `direction` (higher_better, lower_better or descriptive) and either a `z`
    or a `value` with a `league_distribution` ({mean, sd}). Descriptive rows (pace) never feed a
    takeaway. Rows with no gap are skipped; ties keep the earlier row.
    """
    best, best_z = None, None
    for row in rows or []:
        if row.get("direction") in (None, "descriptive"):
            continue
        z = row.get("z")
        if z is None:
            dist = row.get("league_distribution") or {}
            if row.get("value") is None or dist.get("mean") is None:
                continue
            z = standardise(row["value"], dist["mean"], dist.get("sd"))
        size = abs(z)
        if best_z is None or size > best_z:
            best, best_z = row, size
    return best
