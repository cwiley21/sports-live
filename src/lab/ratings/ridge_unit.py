"""Opponent-adjusted pass and rush unit ratings by ridge regression on EPA per play (R-06, R-10).

Learner note (why ridge). A team's raw EPA/play depends on who it played: a great offense that faced
three weak defenses looks better than it is. One regression fixes that. Every play is a row with
    EPA = intercept + off[team with the ball] + def[team defending] + home * (offense is the home team)
and a one-hot "offense" column for every team, a one-hot "defense" column for every team and a home flag.
Fitting it splits "this offense is good" from "this defense is weak". The ridge penalty shrinks every
coefficient toward zero so a small sample cannot produce extreme values; `alpha` sets how hard
(larger = more shrinkage). The intercept is not penalised.

Reading the output. `off` high = strong offense. `def` is EPA ALLOWED, so LOW = strong defense (a
negative number means the defense takes points away). Expected EPA/play for offense A against defense B
at home = intercept + off[A] + def[B] + home. `good_defense_rank` sorts defenses best first so nobody
reads the sign backwards (research Pitfall 9).

As-of rule (R-07, CR-01). `fit_ratings_from_frame` first drops every play and game whose kickoff is not
strictly before `training_bound(cutoff)` (the cutoff minus the longest feature lead and the result lag, see
src/lab/availability.py), before any matrix is built, so nothing about the target week, and no game still in
progress when the week's first prediction is made, can reach the ratings. tests/lab/test_ridge_asof.py
proves it by poisoning the later rows.

Session rule (X-1). Phase 13.1 kills a connection that sits idle in a transaction for 60 seconds. The
two loaders therefore end their transaction before returning, and the fit and projection functions
here take frames and dataclasses only: they never receive a Session.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

import numpy as np
import pandas as pd
from scipy import sparse
from sklearn.linear_model import Ridge
from sqlalchemy import text

from src.lab.availability import training_bound
from src.lab.ratings.margin_win import Z_80, fit_margin_map, fit_win_map, win_prob

# Ridge penalty used when a caller does not pass one (the stored weekly fits).
ALPHA_SELECTED: float = 200.0  # tune.py grid winner on live 2016-2017 plays (2026-11-18); see RECORDED_GRID_MSE

UNITS = ("pass", "rush")
MIN_PLAYS = 5000  # per unit; fewer pre-cutoff plays than this and no fit is made
MIN_TRAIN_GAMES = 3  # the margin map needs at least this many training games

# Shared SQL pieces (static text, no input is ever formatted into them). store.py reuses them so the
# "games available" count and the fit frame can never disagree about what a usable play is.
UNIT_CASE_SQL = (
    "CASE "
    "WHEN p.qb_dropback = 1 AND COALESCE(p.qb_spike, 0) <> 1 THEN 'pass' "
    "WHEN p.rush_attempt = 1 AND COALESCE(p.qb_kneel, 0) <> 1 AND COALESCE(p.qb_scramble, 0) <> 1 "
    "THEN 'rush' END"
)
PLAY_FILTER_SQL = (
    "p.epa IS NOT NULL AND p.posteam IS NOT NULL AND p.defteam IS NOT NULL "
    "AND COALESCE(p.two_point_attempt, 0) <> 1 "
    "AND g.season_type IN ('REG', 'POST') "
    f"AND ({UNIT_CASE_SQL}) IS NOT NULL"
)

PLAY_COLUMNS = ["game_id", "season", "week", "kickoff_utc", "gameday", "posteam", "defteam",
                "home_team", "unit", "epa", "home_flag"]
GAME_COLUMNS = ["game_id", "season", "week", "kickoff_utc", "gameday", "home_team", "away_team",
                "home_score", "away_score"]


# ---------------------------------------------------------------------------
# Loading (the only code in this module that touches a Session)
# ---------------------------------------------------------------------------

def load_play_frame(db, *, max_season: Optional[int] = None) -> pd.DataFrame:
    """One row per usable pass or rush play, joined to its game's kickoff.

    unit: 'pass' = QB dropbacks (sacks and scrambles included, spikes excluded);
          'rush' = designed rushes (kneels and scrambles excluded). Two-point tries and null EPA are out.
    `max_season` (tuning only) caps the seasons read. The read transaction is ended before returning.
    """
    sql = text(
        f"""
        SELECT p.game_id, p.season, p.week, g.kickoff_utc, g.gameday, p.posteam, p.defteam,
               g.home_team, {UNIT_CASE_SQL} AS unit, p.epa,
               CASE WHEN p.posteam = g.home_team THEN 1 ELSE 0 END AS home_flag
          FROM nflverse_plays p
          JOIN nflverse_games g ON g.game_id = p.game_id
         WHERE {PLAY_FILTER_SQL}
           AND (CAST(:max_season AS INTEGER) IS NULL OR p.season <= CAST(:max_season AS INTEGER))
        """
    )
    try:
        rows = db.execute(sql, {"max_season": max_season}).all()
    finally:
        db.commit()  # X-1: no transaction stays open while the caller fits
    return _clean_times(pd.DataFrame(rows, columns=PLAY_COLUMNS))


def load_game_frame(db, *, max_season: Optional[int] = None) -> pd.DataFrame:
    """Every stored REG and POST game with kickoff and final score (scores are null when unplayed)."""
    sql = text(
        """
        SELECT g.game_id, g.season, g.week, g.kickoff_utc, g.gameday, g.home_team, g.away_team,
               g.home_score, g.away_score
          FROM nflverse_games g
         WHERE g.season_type IN ('REG', 'POST')
           AND (CAST(:max_season AS INTEGER) IS NULL OR g.season <= CAST(:max_season AS INTEGER))
        """
    )
    try:
        rows = db.execute(sql, {"max_season": max_season}).all()
    finally:
        db.commit()  # X-1
    return _clean_times(pd.DataFrame(rows, columns=GAME_COLUMNS))


def _clean_times(frame: pd.DataFrame) -> pd.DataFrame:
    frame["kickoff_utc"] = pd.to_datetime(frame["kickoff_utc"], utc=True)
    frame["gameday"] = pd.to_datetime(frame["gameday"])
    return frame


# ---------------------------------------------------------------------------
# The as-of filter
# ---------------------------------------------------------------------------

def _as_utc_timestamp(value: datetime) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def filter_asof(frame: pd.DataFrame, cutoff_utc: datetime) -> pd.DataFrame:
    """Keep rows whose game is strictly before the cutoff: kickoff_utc < cutoff_utc.

    A game with kickoff exactly equal to the cutoff is excluded. When kickoff_utc is null the
    fallback is gameday < the cutoff's calendar date.
    """
    cutoff = _as_utc_timestamp(cutoff_utc)
    kickoff = pd.to_datetime(frame["kickoff_utc"], utc=True)
    gameday = pd.to_datetime(frame["gameday"])
    by_kickoff = (kickoff < cutoff).to_numpy()
    by_day = (gameday < cutoff.tz_convert(None).normalize()).to_numpy()
    return frame[np.where(kickoff.notna().to_numpy(), by_kickoff, by_day)]


# ---------------------------------------------------------------------------
# The fit result
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RatingFitResult:
    """Everything one fit knows. Stored as rating_fits.params_json plus rating_values rows (no pickles)."""
    cutoff_utc: datetime
    alpha: float
    teams: tuple
    off: Mapping[str, Mapping[str, float]]       # unit -> team -> offense coefficient
    defense: Mapping[str, Mapping[str, float]]   # unit -> team -> defense coefficient (EPA ALLOWED)
    intercept: Mapping[str, float]               # unit -> intercept
    home: Mapping[str, float]                    # unit -> home-offense term
    a: float                                     # margin map: margin = a + b * d
    b: float
    resid_sd: float
    win_coef: float                              # win map: p = expit(coef * margin + intercept)
    win_intercept: float
    n_pass_pg: float                             # mean pass / rush plays per team-game in the window
    n_rush_pg: float
    n_plays: Mapping[str, int]
    n_games: int                                 # games with usable plays before the cutoff
    n_train_games: int                           # of those, games with a final score used by the maps
    alpha_grid_mse: Optional[Mapping[str, Any]] = None
    total_points: Optional[Mapping[str, Any]] = None

    @property
    def win_map(self) -> tuple[float, float]:
        return (self.win_coef, self.win_intercept)

    @property
    def plays_per_game(self) -> Mapping[str, float]:
        return {"pass": self.n_pass_pg, "rush": self.n_rush_pg}


def good_defense_rank(fit: RatingFitResult, unit: str) -> list[tuple[str, float]]:
    """Defenses best first. The defense coefficient is EPA ALLOWED, so LOWER is BETTER."""
    return sorted(fit.defense[unit].items(), key=lambda kv: (kv[1], kv[0]))


def expected_epa(fit: RatingFitResult, unit: str, off_team: str, def_team: str, offense_is_home: bool) -> float:
    """intercept + off[off_team] + def[def_team] + home term (if the offense is the home team)."""
    return (fit.intercept[unit] + fit.off[unit][off_team] + fit.defense[unit][def_team]
            + (fit.home[unit] if offense_is_home else 0.0))


# ---------------------------------------------------------------------------
# Fitting
# ---------------------------------------------------------------------------

def _design_matrix(off_idx: np.ndarray, def_idx: np.ndarray, home_flag: np.ndarray, n_teams: int):
    """Sparse one-hot design: [offense teams | defense teams | home flag]."""
    n = len(off_idx)
    home_rows = np.nonzero(home_flag)[0]
    rows = np.concatenate([np.arange(n), np.arange(n), home_rows])
    cols = np.concatenate([off_idx, n_teams + def_idx, np.full(len(home_rows), 2 * n_teams)])
    return sparse.csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, 2 * n_teams + 1))


def _fit_unit(unit_plays: pd.DataFrame, index: Mapping[str, int], alpha: float):
    n_teams = len(index)
    off_idx = unit_plays["posteam"].map(index).to_numpy(dtype=np.int64)
    def_idx = unit_plays["defteam"].map(index).to_numpy(dtype=np.int64)
    home = unit_plays["home_flag"].to_numpy(dtype=np.int64)
    x = _design_matrix(off_idx, def_idx, home, n_teams)
    y = unit_plays["epa"].to_numpy(dtype=float)
    # sparse_cg is the sparse solver that handles an unpenalised intercept; a tight tol makes it
    # match the closed form (checked in tests) rather than stopping early.
    model = Ridge(alpha=alpha, fit_intercept=True, solver="sparse_cg", tol=1e-10)
    model.fit(x, y)
    coef = model.coef_
    return coef[:n_teams], coef[n_teams:2 * n_teams], float(coef[2 * n_teams]), float(model.intercept_)


def fit_ratings_from_frame(
    plays: pd.DataFrame,
    games: pd.DataFrame,
    cutoff_utc: datetime,
    alpha: float,
    *,
    min_plays: int = MIN_PLAYS,
) -> Optional[RatingFitResult]:
    """Fit pass and rush ratings from plays in games that finished before `cutoff_utc`.

    "Finished" is `training_bound(cutoff_utc)`: kickoff strictly before the cutoff minus the feature lead and
    the result lag, so every result used is known when the week's first game is predicted. `cutoff_utc`
    itself is still the week's first kickoff and is what the result records.

    Returns None when either unit has fewer than `min_plays` usable rows or too few scored games exist
    to fit the margin map. The filter runs FIRST, so later rows cannot influence anything.
    """
    bound = training_bound(_as_utc_timestamp(cutoff_utc))
    p = filter_asof(plays, bound)
    g = filter_asof(games, bound)
    counts = {u: int((p["unit"] == u).sum()) for u in UNITS}
    if any(counts[u] < min_plays for u in UNITS):
        return None

    teams = tuple(sorted(set(p["posteam"]) | set(p["defteam"])))
    index = {t: i for i, t in enumerate(teams)}
    off: dict[str, dict[str, float]] = {}
    defense: dict[str, dict[str, float]] = {}
    intercept: dict[str, float] = {}
    home: dict[str, float] = {}
    for unit in UNITS:
        off_c, def_c, home_c, icpt = _fit_unit(p[p["unit"] == unit], index, alpha)
        off[unit] = {t: float(off_c[i]) for t, i in index.items()}
        defense[unit] = {t: float(def_c[i]) for t, i in index.items()}
        home[unit], intercept[unit] = home_c, icpt

    team_games = int(len(p[["game_id", "posteam"]].drop_duplicates()))
    n_pass_pg = counts["pass"] / team_games
    n_rush_pg = counts["rush"] / team_games
    game_ids_with_plays = set(p["game_id"])

    scored = g[
        g["game_id"].isin(game_ids_with_plays)
        & g["home_score"].notna() & g["away_score"].notna()
        & g["home_team"].isin(index.keys()) & g["away_team"].isin(index.keys())
    ]
    if len(scored) < MIN_TRAIN_GAMES:
        return None

    partial = RatingFitResult(
        cutoff_utc=_as_utc_timestamp(cutoff_utc).to_pydatetime(), alpha=float(alpha), teams=teams,
        off=off, defense=defense, intercept=intercept, home=home,
        a=0.0, b=0.0, resid_sd=0.0, win_coef=0.0, win_intercept=0.0,
        n_pass_pg=n_pass_pg, n_rush_pg=n_rush_pg, n_plays=counts,
        n_games=len(game_ids_with_plays), n_train_games=len(scored),
    )
    d = np.array([_rating_diff(partial, h, a) for h, a in zip(scored["home_team"], scored["away_team"])])
    margin = (scored["home_score"] - scored["away_score"]).to_numpy(dtype=float)
    a_coef, b_coef, resid_sd = fit_margin_map(d, margin)

    decided = margin != 0  # a tie has no winner, so it carries no information for the win curve
    win_coef, win_icpt = fit_win_map(a_coef + b_coef * d[decided], (margin[decided] > 0).astype(int))
    return RatingFitResult(
        cutoff_utc=partial.cutoff_utc, alpha=partial.alpha, teams=teams, off=off, defense=defense,
        intercept=intercept, home=home, a=a_coef, b=b_coef, resid_sd=resid_sd,
        win_coef=win_coef, win_intercept=win_icpt, n_pass_pg=n_pass_pg, n_rush_pg=n_rush_pg,
        n_plays=counts, n_games=partial.n_games, n_train_games=partial.n_train_games,
    )


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------

def _unit_edge(fit: RatingFitResult, unit: str, home_team: str, away_team: str) -> float:
    """Expected EPA/play edge of the home side in one unit: its offense plus the away defense and the
    home term, minus the away offense plus the home defense."""
    return (fit.off[unit][home_team] + fit.defense[unit][away_team] + fit.home[unit]
            - fit.off[unit][away_team] - fit.defense[unit][home_team])


def _rating_diff(fit: RatingFitResult, home_team: str, away_team: str) -> float:
    """d = n_pass * pass edge + n_rush * rush edge (expected EPA over a typical game's plays)."""
    return (fit.n_pass_pg * _unit_edge(fit, "pass", home_team, away_team)
            + fit.n_rush_pg * _unit_edge(fit, "rush", home_team, away_team))


def project_game(fit: RatingFitResult, home_team: str, away_team: str) -> Optional[dict]:
    """Projected margin (home minus away), win probability and an 80 percent range, plus drivers.

    Returns None when either team is not in the fit. Contribution terms are in points and sum, together
    with `a`, to margin_hat exactly. margin_hat = a + b * d.
    """
    if home_team not in fit.teams or away_team not in fit.teams:
        return None
    b = fit.b
    n = fit.plays_per_game
    h, a_ = home_team, away_team
    terms = [
        ("home_pass_off_vs_away_pass_def", b * n["pass"] * (fit.off["pass"][h] + fit.defense["pass"][a_])),
        ("home_rush_off_vs_away_rush_def", b * n["rush"] * (fit.off["rush"][h] + fit.defense["rush"][a_])),
        ("away_pass_off_vs_home_pass_def", -b * n["pass"] * (fit.off["pass"][a_] + fit.defense["pass"][h])),
        ("away_rush_off_vs_home_rush_def", -b * n["rush"] * (fit.off["rush"][a_] + fit.defense["rush"][h])),
        ("home_field", b * (n["pass"] * fit.home["pass"] + n["rush"] * fit.home["rush"])),
    ]
    margin_hat = fit.a + b * _rating_diff(fit, h, a_)
    margin_lo = margin_hat - Z_80 * fit.resid_sd
    margin_hi = margin_hat + Z_80 * fit.resid_sd
    probs = [win_prob(fit.win_map, m) for m in (margin_lo, margin_hat, margin_hi)]
    return {
        "margin_hat": margin_hat, "margin_lo": margin_lo, "margin_hi": margin_hi,
        "p_home": probs[1], "p_lo": min(probs), "p_hi": max(probs),
        "contributions": [{"key": key, "points": float(points)} for key, points in terms],
        "intercept_points": fit.a,
    }
