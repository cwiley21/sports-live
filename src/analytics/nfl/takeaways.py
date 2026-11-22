"""Server-side takeaway sentences from the UI-SPEC templates (T1, T3, T4, T5, T6).

Pure functions, stdlib only. Nothing here describes a prediction: every sentence reports
published or aggregated values. `window_k` is the real game count of a non-Season window
(None means the whole season).
"""

from __future__ import annotations


def ordinal(n: int) -> str:
    n = int(n)
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def window_phrase(window_k: int | None) -> str:
    """' over the last 3 games' / ' over the last game'; empty for the season."""
    if window_k is None:
        return ""
    return " over the last game" if window_k == 1 else f" over the last {window_k} games"


# Descriptive metrics have no better/worse direction, so their T1 sentence needs wording that
# fits the metric itself: (phrase for a high percentile, phrase for a low percentile). A
# descriptive metric missing from this map gets no T1 sentence at all.
DESCRIPTIVE_PHRASES = {
    "adot": ("Throws deeper than", "Shorter than"),
    "ngs_time_to_throw": ("Holds the ball longer than", "Gets the ball out faster than"),
    "air_yards_share": ("Draws a bigger share of team air yards than",
                        "Draws a smaller share of team air yards than"),
}


def t1(p: int, position: str, metric_label: str, *, descriptive: bool = False,
       value_text: str = "", high_phrase: str = "Throws deeper than",
       low_phrase: str = "Shorter than", window_k: int | None = None) -> str:
    """Percentile takeaway above the percentile bars."""
    p = int(p)
    win = window_phrase(window_k)
    if descriptive:
        tail = f" ({value_text})" if value_text else ""
        if p >= 50:
            return f"{high_phrase} {max(1, p)}% of {position}s{tail}{win}."
        return f"{low_phrase} {max(1, 100 - p)}% of {position}s{tail}{win}."
    if p >= 90:
        return f"Top {max(1, 100 - p)}% of {position}s in {metric_label}{win}."
    if p >= 60:
        return f"Above the {position} average in {metric_label} ({ordinal(p)} percentile){win}."
    if p >= 40:
        return f"Near the {position} average in {metric_label}{win}."
    if p > 10:
        return f"Below the {position} average in {metric_label} ({ordinal(p)} percentile){win}."
    return f"Bottom {max(1, p)}% of {position}s in {metric_label}{win}."


def t3(k: int, value: float, season_value: float, unit: str, *, tol: float = 0.02,
       decimals: int = 2) -> str:
    """Recent games against the season; k is the real game count compared."""
    head = "Last game" if k == 1 else f"Last {k} games"
    now = f"{value:+.{decimals}f}"
    base = f"{season_value:+.{decimals}f}"
    if abs(value - season_value) < tol:
        return f"{head}: {now} {unit}, in line with the season."
    word = "up" if value > season_value else "down"
    return f"{head}: {now} {unit}, {word} from {base} for the season."


def t4(team: str, group: str, rank: int, delta: float, better: bool, *,
       metric_label: str = "EPA/play", n_teams: int = 32, decimals: int = 2,
       window_k: int | None = None) -> str:
    """Tendencies takeaway: rank and gap to league average for the largest-gap metric."""
    size = f"{abs(delta):.{decimals}f}"
    gap = f"+{size} better" if better else f"{size} worse"
    return (f"{team} {group} is {ordinal(rank)} of {n_teams} in {metric_label}, "
            f"{gap} than league average{window_phrase(window_k)}.")


def t5(team: str, quadrant: str, off_rank: int, def_rank: int) -> str:
    """Quadrant takeaway, e.g. quadrant='strong offense, weak defense'."""
    return (f"{team} sit in the {quadrant} corner: {ordinal(off_rank)} on offense, "
            f"{ordinal(def_rank)} on defense.")


def t6(side: str, team: str, value_text: str, rank: int, opp_team: str, opp_rank: int, *,
       n_teams: int = 32) -> str:
    """Outlook takeaway naming the defending team (F1).

    side='offense': team's offense versus opp_team's defense. side='defense': team's
    defense versus opp_team's offense (teams swapped by the caller's gap rule).
    """
    if side == "offense":
        return (f"{possessive(team)} offense ({value_text}, {ordinal(rank)} of {n_teams}) "
                f"faces the {possessive(opp_team)} defense, {ordinal(opp_rank)} of {n_teams} "
                f"in EPA allowed.")
    if side == "defense":
        return (f"{possessive(team)} defense ({value_text}, {ordinal(rank)} of {n_teams}) "
                f"faces the {possessive(opp_team)} offense, {ordinal(opp_rank)} of {n_teams} "
                f"in EPA/play.")
    raise ValueError(f"side must be offense or defense, got {side!r}")


def pick_takeaway_metric(rows, *, by: str = "percentile") -> dict | None:
    """Choose the row that feeds a takeaway.

    rows: dicts with `direction`, plus `percentile` (by='percentile') or `z` (by='z').
    Directional rows win; descriptive rows are used only when no directional row has a
    value. Ties keep the earlier row. Distance is abs(p - 50) or abs(z).
    """
    def dist(row):
        v = row.get(by)
        if v is None:
            return None
        return abs(v - 50) if by == "percentile" else abs(v)

    for descriptive in (False, True):
        pool = [r for r in rows
                if (r.get("direction") == "descriptive") == descriptive and dist(r) is not None]
        if by == "z" and descriptive:
            break
        if pool:
            best = pool[0]
            for r in pool[1:]:
                if dist(r) > dist(best):
                    best = r
            return best
    return None


def t9(label: str, value_text: str, p: int, position: str, *, descriptive: bool,
       window_k: int | None = None) -> str:
    """Player volume compared with position peers; descriptive counts carry no value judgment."""
    p = int(p)
    win = window_phrase(window_k)
    near = f"Near the {position} average in {label[:1].lower() + label[1:]}{win}."
    head = f"{label}: {value_text}, "
    if descriptive:
        if p >= 60:
            return f"{head}more than {p}% of {position}{win}."
        if p <= 40:
            return f"{head}fewer than {100 - p}% of {position}{win}."
        return near
    if p >= 90:
        return f"{head}top {max(1, 100 - p)}% of {position}{win}."
    if p >= 60:
        return f"{head}above the {position} average ({ordinal(p)} percentile){win}."
    if p >= 40:
        return near
    if p > 10:
        return f"{head}below the {position} average ({ordinal(p)} percentile){win}."
    return f"{head}bottom {max(1, p)}% of {position}{win}."


# ---------------------------------------------------------------------------
# R-06 outlook sentences (Phase 15). Plain language: the only jargon is "EPA/play", which the card
# already uses. Points are written as "+2.1 pts".
# ---------------------------------------------------------------------------

def _sd(z: float) -> str:
    return f"{abs(z):.1f} SD"


def mismatch(row: dict) -> str:
    """One sentence about the single biggest unit-versus-unit gap.

    `row` carries offense_abbr, defense_abbr, topic ("pass game", "3rd-down conversion"), off_z and def_z
    (both oriented so higher is better for that unit), `flag` (strength meets weakness or None) and `gap`.
    """
    o, d, topic = row["offense_abbr"], row["defense_abbr"], row["topic"]
    off_z, def_z, flag = row["off_z"], row["def_z"], row.get("flag")
    if flag == "offense_over_defense":
        return (f"Biggest mismatch: {possessive(o)} offense is strong in {topic} ({_sd(off_z)} above the league "
                f"average) against {possessive(d)} defense, which is weak there ({_sd(def_z)} below).")
    if flag == "defense_over_offense":
        return (f"Biggest mismatch: {possessive(d)} defense is strong in {topic} ({_sd(def_z)} above the league "
                f"average) against {possessive(o)} offense, which is weak there ({_sd(off_z)} below).")
    gap = row.get("gap") or 0.0
    if abs(gap) < 0.25:
        return f"No clear mismatch: {possessive(o)} offense and {possessive(d)} defense are about even in {topic}."
    side = o if gap > 0 else d
    unit = "offense" if gap > 0 else "defense"
    return (f"Biggest gap: {possessive(side)} {unit} has the edge in {topic} "
            f"({_sd(gap)} apart, offense {o} against defense {d}).")


_DRIVER_TEMPLATES = {
    "home_pass_off_vs_away_pass_def": "{team} pass offense against {opp} pass defense",
    "home_rush_off_vs_away_rush_def": "{team} rush offense against {opp} rush defense",
    "away_pass_off_vs_home_pass_def": "{team} pass offense against {opp} pass defense",
    "away_rush_off_vs_home_rush_def": "{team} rush offense against {opp} rush defense",
    "home_field": "Home field for {team}",
}


def driver_text(term_key: str, team_abbr: str, opp_abbr: str, points: float) -> str:
    """One driver of the model margin. `points` is seen from `team_abbr` (positive helps that team)."""
    try:
        template = _DRIVER_TEMPLATES[term_key]
    except KeyError:
        raise ValueError(f"unknown driver term {term_key!r}") from None
    head = template.format(team=possessive(team_abbr), opp=possessive(opp_abbr))
    return f"{head}: {points:+.1f} pts."


def track_text(track: dict | None) -> str:
    """The honest backtest verdict shown under the model-versus-market numbers."""
    if not track:
        return "No backtest yet for this model."
    n = track.get("n")
    games = f" over {int(n):,} games" if n else ""
    skill, lo, hi = track.get("skill_vs_market"), track.get("ci_lo"), track.get("ci_hi")
    beats = track.get("beats_market")
    if skill is None or lo is None or hi is None:
        return (f"Backtested against the market{games}, but the model cannot be told apart from the market "
                f"(no usable comparison interval).")
    detail = f"Brier skill {skill * 100:+.1f}%, 95% interval {lo * 100:+.1f}% to {hi * 100:+.1f}%{games}"
    if beats is True:
        return f"Backtested ahead of the market ({detail})."
    if beats is False:
        return f"Backtested behind the market: the model does not beat the market ({detail})."
    return f"Backtested, the model cannot be told apart from the market ({detail}). Treat any edge as unproven."
