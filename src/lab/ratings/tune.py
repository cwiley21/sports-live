"""Choose the ridge penalty alpha on seasons BEFORE the reporting window (research Pitfall 8).

Run it with:  python -m src.lab.ratings.tune

Learner note. A larger alpha shrinks every team rating harder toward zero. Too small and a team's
rating chases noise; too large and real differences get squashed. We pick the alpha whose ratings
predict EPA on plays they have not seen. Doing that on the same games we later report would make the
results look better than they are (optimistic), so we tune ONLY on the 2017 season: for every week of
2017, fit on plays strictly before that week's first kickoff (all of 2016 plus the earlier 2017 weeks),
predict the week's plays, and accumulate the play-level mean squared error. The reporting window
starts in 2018, so the reported backtest never touches the data used to pick alpha. `max_season`
(default 2017) is enforced: nothing later is even loaded.

Session rule (X-1). The frames are loaded once through the Task 1 loaders, which end their transaction,
and every alpha and week fold then runs in memory. No Session is open across the loop.

Recorded grid. Run 2026-11-18 READ-ONLY against the live nfl_live database (2016-2017 plays).
The winner (200) sits at the top edge of the grid, but mse_total changes by under 0.15 percent across
the whole grid, so the fit is insensitive to alpha in this range:

    alpha   mse_pass   mse_rush   mse_total
    5       2.516916   0.947073   1.899642
    10      2.516799   0.946974   1.899532
    25      2.516469   0.946701   1.899224
    50      2.515974   0.946311   1.898771
    100     2.515159   0.945711   1.898040
    200     2.514027   0.944943   1.897051
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from src.lab.ratings.ridge_unit import (
    MIN_PLAYS, UNITS, fit_ratings_from_frame, load_game_frame, load_play_frame,
)

logger = logging.getLogger(__name__)

ALPHA_GRID = (5, 10, 25, 50, 100, 200)
TUNE_SEASON = 2017  # the season whose weeks are held out, one at a time
MAX_SEASON = 2017   # nothing later than this is read (the reporting window starts in 2018)

# Filled in from the one tuning run (alpha as text -> held-out MSE). ensure_fit stores it in
# rating_fits.params_json["alpha_grid_mse"] so every stored fit says how its alpha was chosen.
RECORDED_GRID_MSE: dict = {
    "5": {"mse_pass": 2.516916, "mse_rush": 0.947073, "mse_total": 1.899642},
    "10": {"mse_pass": 2.516799, "mse_rush": 0.946974, "mse_total": 1.899532},
    "25": {"mse_pass": 2.516469, "mse_rush": 0.946701, "mse_total": 1.899224},
    "50": {"mse_pass": 2.515974, "mse_rush": 0.946311, "mse_total": 1.898771},
    "100": {"mse_pass": 2.515159, "mse_rush": 0.945711, "mse_total": 1.89804},
    "200": {"mse_pass": 2.514027, "mse_rush": 0.944943, "mse_total": 1.897051},
}


def _week_cutoffs(games: pd.DataFrame, season: int) -> dict[int, datetime]:
    """Earliest kickoff of each week of `season` (the same rule backtest and live use)."""
    g = games[(games["season"] == season) & games["week"].notna()]
    cutoffs: dict[int, datetime] = {}
    for week, rows in g.groupby("week"):
        kickoff = rows["kickoff_utc"].min()
        if pd.isna(kickoff):
            day = rows["gameday"].min()
            if pd.isna(day):
                continue
            kickoff = pd.Timestamp(day).tz_localize("UTC")
        cutoffs[int(week)] = kickoff.to_pydatetime()
    return cutoffs


def _predict(fit, unit: str, held: pd.DataFrame) -> np.ndarray:
    """intercept + off[posteam] + def[defteam] + home * flag, NaN for a team the fit has not seen."""
    off = held["posteam"].map(fit.off[unit]).to_numpy(dtype=float)
    dfn = held["defteam"].map(fit.defense[unit]).to_numpy(dtype=float)
    return fit.intercept[unit] + off + dfn + fit.home[unit] * held["home_flag"].to_numpy(dtype=float)


def tune_frames(
    plays: pd.DataFrame, games: pd.DataFrame, *, test_season: int = TUNE_SEASON,
    alphas: Sequence[float] = ALPHA_GRID, min_plays: int = MIN_PLAYS,
) -> dict[float, dict]:
    """Walk forward over the weeks of `test_season` for each alpha; pure, frames in and a table out."""
    cutoffs = _week_cutoffs(games, test_season)
    season_plays = plays[plays["season"] == test_season]
    table: dict[float, dict] = {}
    for alpha in alphas:
        sse = {u: 0.0 for u in UNITS}
        n = {u: 0 for u in UNITS}
        folds = 0
        for week in sorted(cutoffs):
            held = season_plays[season_plays["week"] == week]
            if held.empty:
                continue
            fit = fit_ratings_from_frame(plays, games, cutoffs[week], alpha, min_plays=min_plays)
            if fit is None:
                continue
            folds += 1
            for unit in UNITS:
                rows = held[held["unit"] == unit]
                err = rows["epa"].to_numpy(dtype=float) - _predict(fit, unit, rows)
                err = err[~np.isnan(err)]
                sse[unit] += float(np.sum(err ** 2))
                n[unit] += int(len(err))
        mse = {u: (sse[u] / n[u] if n[u] else float("nan")) for u in UNITS}
        total_n = n["pass"] + n["rush"]
        table[float(alpha)] = {
            "mse_pass": mse["pass"], "mse_rush": mse["rush"],
            "mse_total": ((sse["pass"] + sse["rush"]) / total_n) if total_n else float("nan"),
            "n_pass": n["pass"], "n_rush": n["rush"], "folds": folds,
        }
    return table


def tune(
    db, *, test_season: int = TUNE_SEASON, max_season: int = MAX_SEASON,
    alphas: Sequence[float] = ALPHA_GRID, min_plays: int = MIN_PLAYS,
) -> dict[float, dict]:
    """Load the 2016..max_season frames once (ending the transaction), then tune in memory."""
    if test_season > max_season:
        raise ValueError(f"test_season {test_season} is after max_season {max_season}")
    plays = load_play_frame(db, max_season=max_season)
    games = load_game_frame(db, max_season=max_season)
    return tune_frames(plays, games, test_season=test_season, alphas=alphas, min_plays=min_plays)


def select_alpha(table: Mapping[float, Mapping[str, float]]) -> float:
    """Alpha with the lowest total MSE; ties (within 1e-12) go to the larger alpha."""
    usable = {a: r["mse_total"] for a, r in table.items() if not np.isnan(r["mse_total"])}
    if not usable:
        raise ValueError("no alpha produced a usable fold")
    best = min(usable.values())
    return max(a for a, v in usable.items() if v <= best + 1e-12)


def grid_for_storage(table: Mapping[float, Mapping[str, float]]) -> dict:
    """JSON-safe form of the table (string keys), as stored in params_json['alpha_grid_mse']."""
    return {f"{a:g}": {k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in row.items()}
            for a, row in table.items()}


def format_table(table: Mapping[float, Mapping[str, float]]) -> str:
    lines = ["alpha   mse_pass   mse_rush   mse_total"]
    for alpha in sorted(table):
        r = table[alpha]
        lines.append(f"{alpha:<7g} {r['mse_pass']:.6f}   {r['mse_rush']:.6f}   {r['mse_total']:.6f}")
    return "\n".join(lines)


def main() -> None:
    from src.core.database import SessionLocal, engine

    print(f"tuning on database: {engine.url.database}")
    db = SessionLocal()
    try:
        table = tune(db)
    finally:
        db.close()
    print(format_table(table))
    print(f"best alpha (lowest mse_total, ties -> larger): {select_alpha(table):g}")


if __name__ == "__main__":  # pragma: no cover
    main()
