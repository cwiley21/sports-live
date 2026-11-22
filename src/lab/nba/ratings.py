"""NBA opponent-adjusted ratings: points per 100 possessions (offense, defense, home) plus pace.

Learner notes.
* The model. Every team-game is one row. The target is points scored per 100 possessions. The features are
  a one-hot "who is on offense", a one-hot "who is on defense" and a home flag, fitted with a ridge. Offense
  and defense coefficients are therefore opponent-adjusted: a team that scores 115 against strong defenses
  is rated higher than one that scores 115 against weak ones. The adjusted offensive rating of a team is
  `intercept + off[team]`, its adjusted defensive rating (points allowed per 100) is `intercept + def[team]`.
* Ridge strength comes from RidgeCV (efficient leave-one-out) inside the rows the fit trains on.
* The projection ranges use residual SDs from held-out games (5-fold by game), scored with the same pace-mean
  possession estimate the projection uses, so neither in-sample fit nor the pace error is left out.
* Pace is pooled (total possessions divided by games), never a mean of per-game ratios.
* No leakage. A game is training data only when its result is knowable before the block's first prediction:
  tip-off plus RESULT_LAG is strictly before `cutoff - FEATURE_LEAD` (the same bound the NFL fit uses).
* Fits live in `rating_fits` (sport "nba", kind "ridge_ppp", week = the Eastern ISO-week block key, the
  same block the walk-forward folds use). A leader-gated job writes them; a web request only reads them
  (T-15.1-67). Session rule X-1: read, commit, fit with no transaction open, then one short write.
"""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd
from sqlalchemy import delete, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.lab.availability import FEATURE_LEAD, RESULT_LAG
from src.lab.nba import REG_SEASON_TYPE, SPORT
from src.lab.nba.features import block_key
from src.models import RatingFit

logger = logging.getLogger(__name__)

KIND = "ridge_ppp"
RIDGE_ALPHAS = (1.0, 10.0, 100.0, 1000.0, 10000.0)
MIN_GAMES = 150
CV_FOLDS = 5  # the residual SDs behind the projection ranges come from games held out of the fit
UPCOMING_DAYS = 8

COLUMNS = ["game_id", "team", "opp", "is_home", "pts", "poss", "tip"]

_ROWS_SQL = text(
    "SELECT game_id, team_id, opp_team_id, is_home, pts, poss_game, game_date FROM nba_team_game "
    "WHERE season = :season AND season_type = :season_type AND pts IS NOT NULL AND poss_game IS NOT NULL "
    "AND poss_game > 0 AND opp_team_id IS NOT NULL AND is_home IS NOT NULL AND game_date IS NOT NULL"
)
_BLOCKS_SQL = text(
    "SELECT season, game_date FROM games WHERE sport = :sport AND season_type = :season_type "
    "AND season IS NOT NULL AND game_date >= :start AND game_date <= :end"
)
_BLOCK_START_SQL = text(
    "SELECT game_date FROM games WHERE sport = :sport AND season_type = :season_type AND season = :season "
    "AND game_date IS NOT NULL"
)


def _aware(naive_utc: datetime) -> datetime:
    return naive_utc.replace(tzinfo=timezone.utc) if naive_utc.tzinfo is None else naive_utc.astimezone(timezone.utc)


def _training_rows(rows: pd.DataFrame, cutoff: datetime) -> pd.DataFrame:
    """Team-game rows whose result is known before the block's first prediction, with both teams present."""
    if rows is None or len(rows) == 0:
        return pd.DataFrame(columns=COLUMNS)
    cut = pd.Timestamp(_aware(cutoff)) - FEATURE_LEAD
    tip = pd.to_datetime(rows["tip"])
    tip = tip.dt.tz_localize("UTC") if tip.dt.tz is None else tip.dt.tz_convert("UTC")
    known = (tip + RESULT_LAG) < cut
    frame = rows[known.to_numpy()].dropna(subset=["pts", "poss"])
    frame = frame[frame["poss"] > 0]
    both = frame.groupby("game_id")["team"].transform("count") == 2
    return frame[both.to_numpy()]


def count_training_games(rows: pd.DataFrame, cutoff: datetime) -> int:
    return int(_training_rows(rows, cutoff)["game_id"].nunique())


def fit_nba_ratings(rows: pd.DataFrame, cutoff: datetime, *, min_games: Optional[int] = None) -> Optional[dict]:
    """Ridge on points per 100 possessions; json-safe dict, or None with fewer than `min_games` known games."""
    from sklearn.linear_model import RidgeCV  # kept local: the outlook module never imports this one

    min_games = MIN_GAMES if min_games is None else min_games
    frame = _training_rows(rows, cutoff).sort_values(["game_id", "is_home"], ascending=[True, False])
    n_games = int(frame["game_id"].nunique())
    if n_games < min_games:
        return None
    teams = sorted(set(frame["team"]) | set(frame["opp"]))
    idx = {t: i for i, t in enumerate(teams)}
    k = len(teams)
    n = len(frame)
    x = np.zeros((n, 2 * k + 1))
    team_ix = frame["team"].map(idx).to_numpy()
    opp_ix = frame["opp"].map(idx).to_numpy()
    r = np.arange(n)
    x[r, team_ix] = 1.0
    x[r, k + opp_ix] = 1.0
    x[:, 2 * k] = frame["is_home"].to_numpy(dtype=float)
    poss = frame["poss"].to_numpy(dtype=float)
    y = 100.0 * frame["pts"].to_numpy(dtype=float) / poss
    model = RidgeCV(alphas=RIDGE_ALPHAS).fit(x, y)
    sd_m, sd_t = _holdout_sds(frame, x, y, float(model.alpha_))
    coef = model.coef_
    pace_sum = frame.groupby("team")["poss"].sum()
    pace_n = frame.groupby("team")["game_id"].nunique()
    return {
        "version": 1,
        "intercept": float(model.intercept_),
        "home": float(coef[2 * k]),
        "off": {t: float(coef[idx[t]]) for t in teams},
        "def": {t: float(coef[k + idx[t]]) for t in teams},
        "pace": {t: float(pace_sum[t] / pace_n[t]) for t in pace_sum.index},       # pooled possessions / games
        "games": {t: int(pace_n[t]) for t in pace_n.index},
        "alpha": float(model.alpha_),
        "n_games": n_games,
        "resid_sd_margin": sd_m if math.isfinite(sd_m) else None,                  # game points, margin
        "resid_sd_total": sd_t if math.isfinite(sd_t) else None,                   # game points, total
    }


def _holdout_sds(frame: pd.DataFrame, x: np.ndarray, y: np.ndarray, alpha: float) -> tuple[float, float]:
    """(margin SD, total SD) of game-point errors on held-out games, scored the way the projection is.

    The projection predicts per-100 ratings and scales them by the mean of the two teams' pooled pace, not by
    the possessions the game turned out to have. So each held-out game is predicted by a ridge fit without it
    and scaled by `(pace[team] + pace[opp]) / 2` from the training games only: both the rating error and the
    pace error enter the SD, and the "80% range" built on it is not too narrow. Games are split into CV_FOLDS
    folds by position in game-id order; both rows of a game stay in one fold.
    """
    from sklearn.linear_model import Ridge

    game_ids = frame["game_id"].to_numpy()
    _, game_ix = np.unique(game_ids.astype(str), return_inverse=True)
    fold = game_ix % CV_FOLDS
    teams = frame["team"].to_numpy()
    opps = frame["opp"].to_numpy()
    poss = frame["poss"].to_numpy(dtype=float)
    pred_pts = np.full(len(frame), np.nan)
    for f in range(CV_FOLDS):
        test = fold == f
        if not test.any() or test.all():
            continue
        train = ~test
        per100 = Ridge(alpha=alpha).fit(x[train], y[train]).predict(x[test])
        tr = pd.DataFrame({"team": teams[train], "poss": poss[train], "game_id": game_ids[train]})
        pace = (tr.groupby("team")["poss"].sum() / tr.groupby("team")["game_id"].nunique()).to_dict()
        exp_poss = np.array([(pace.get(t, np.nan) + pace.get(o, np.nan)) / 2.0
                             for t, o in zip(teams[test], opps[test])])
        pred_pts[test] = per100 * exp_poss / 100.0
    work = pd.DataFrame({"game_id": game_ids, "is_home": frame["is_home"].to_numpy(dtype=bool),
                         "pts": frame["pts"].to_numpy(dtype=float), "pred": pred_pts})
    home = work[work["is_home"]].set_index("game_id")
    away = work[~work["is_home"]].set_index("game_id")
    both = home.join(away, lsuffix="_h", rsuffix="_a", how="inner").dropna(subset=["pred_h", "pred_a"])
    if len(both) < 2:
        return float("nan"), float("nan")
    margin_res = (both["pts_h"] - both["pts_a"]) - (both["pred_h"] - both["pred_a"])
    total_res = (both["pts_h"] + both["pts_a"]) - (both["pred_h"] + both["pred_a"])
    return float(np.std(margin_res, ddof=1)), float(np.std(total_res, ddof=1))


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------

def load_team_game_frame(db, season: int) -> pd.DataFrame:
    """Team-game rows with a known score and possession count for one season; ends its transaction (X-1)."""
    try:
        data = db.execute(_ROWS_SQL, {"season": int(season), "season_type": REG_SEASON_TYPE}).fetchall()
    finally:
        db.commit()
    return pd.DataFrame([tuple(r) for r in data], columns=COLUMNS)


def block_cutoff(db, season: int, block: int) -> Optional[datetime]:
    """First tip-off (aware UTC) among the block's regular-season games, else None."""
    tips = [r[0] for r in db.execute(_BLOCK_START_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                                        "season": int(season)}).fetchall()]
    in_block = [t for t in tips if block_key(t) == int(block)]
    return _aware(min(in_block)) if in_block else None


def _same_cutoff(a: Optional[datetime], b: datetime) -> bool:
    return a is not None and _aware(a) == _aware(b)


def ensure_nba_fit(db, season: int, block: int, *, min_games: Optional[int] = None,
                   rows: Optional[pd.DataFrame] = None) -> tuple[Optional[int], str]:
    """(fit id or None, status) for one (season, block): cached | fitted | unavailable. Idempotent."""
    min_games = MIN_GAMES if min_games is None else min_games
    cutoff = block_cutoff(db, season, block)
    existing = db.execute(select(RatingFit.id, RatingFit.n_games, RatingFit.cutoff_utc).where(
        RatingFit.sport == SPORT, RatingFit.kind == KIND, RatingFit.season == season,
        RatingFit.week == block)).first()
    db.commit()
    if cutoff is None:
        return None, "unavailable"
    if rows is None:
        rows = load_team_game_frame(db, season)
    available = count_training_games(rows, cutoff)
    if existing is not None and _same_cutoff(existing.cutoff_utc, cutoff) and (existing.n_games or 0) >= available:
        return int(existing.id), "cached"
    if available < min_games:
        return (int(existing.id), "cached") if existing is not None else (None, "unavailable")
    # no transaction is open here (X-1)
    params = fit_nba_ratings(rows, cutoff, min_games=min_games)
    if params is None:
        return None, "unavailable"
    try:
        if existing is not None:
            db.execute(delete(RatingFit).where(
                RatingFit.id == existing.id,
                or_(RatingFit.n_games < params["n_games"], RatingFit.cutoff_utc != cutoff)))
        fit_id = db.execute(
            pg_insert(RatingFit).values(
                sport=SPORT, kind=KIND, season=season, week=block, cutoff_utc=cutoff, alpha=params["alpha"],
                n_games=params["n_games"], params_json=params,
            ).on_conflict_do_nothing(constraint="uq_rating_fit_key").returning(RatingFit.id)).scalar()
        if fit_id is None:  # another worker stored this block first (or the existing row is still current)
            fit_id = db.execute(select(RatingFit.id).where(
                RatingFit.sport == SPORT, RatingFit.kind == KIND, RatingFit.season == season,
                RatingFit.week == block)).scalar_one()
            status = "cached"
        else:
            status = "fitted"
        db.commit()
    except Exception:
        db.rollback()
        raise
    return int(fit_id), status


def latest_nba_fit(db, espn_game_id: str, *, now: datetime) -> Optional[dict]:
    """The newest stored fit for the game's season whose cutoff is at or before min(now, the game's tip-off).

    Returns {"season", "block", "cutoff", "n_games", "params"} or None. Read-only.
    """
    game = db.execute(
        text("SELECT season, game_date FROM games WHERE sport = :sport AND espn_id = :espn_id"),
        {"sport": SPORT, "espn_id": str(espn_game_id)}).first()
    if game is None or game[0] is None:
        return None
    limit = _aware(now)
    if game[1] is not None:
        limit = min(limit, _aware(game[1]))
    row = db.execute(
        select(RatingFit).where(RatingFit.sport == SPORT, RatingFit.kind == KIND, RatingFit.season == game[0],
                                RatingFit.cutoff_utc <= limit)
        .order_by(RatingFit.cutoff_utc.desc(), RatingFit.id.desc()).limit(1)).scalar_one_or_none()
    if row is None or not isinstance(row.params_json, dict):
        return None
    return {"season": int(row.season), "block": int(row.week), "cutoff": _aware(row.cutoff_utc),
            "n_games": row.n_games, "params": dict(row.params_json)}


# ---------------------------------------------------------------------------
# refresh job
# ---------------------------------------------------------------------------

def _targets(db, now: datetime) -> list[tuple[int, int]]:
    """(season, block) for the block holding `now` and any block with a game tipping within 8 days."""
    now_n = _aware(now).replace(tzinfo=None)
    rows = db.execute(_BLOCKS_SQL, {"sport": SPORT, "season_type": REG_SEASON_TYPE,
                                    "start": now_n - timedelta(days=7),
                                    "end": now_n + timedelta(days=UPCOMING_DAYS)}).fetchall()
    db.commit()
    current = block_key(now_n)
    out = set()
    for season, tip in rows:
        b = block_key(tip)
        if b == current or tip > now_n:
            out.add((int(season), b))
    return sorted(out)


def _refresh_one(session_factory: Callable[[], Any], season: int, block: int) -> str:
    db = session_factory()  # its own Session, opened and closed here (never shared across threads)
    try:
        return ensure_nba_fit(db, season, block)[1]
    finally:
        db.close()


async def refresh_nba_ratings(session_factory: Callable[[], Any], now: datetime) -> dict:
    """Refit the current block and the next one when a game tips within 8 days; one worker thread per fit."""
    db = session_factory()
    try:
        targets = _targets(db, now)
    finally:
        db.close()
    counts = {"targets": len(targets), "fitted": 0, "cached": 0, "unavailable": 0, "failed": 0}
    for season, block in targets:
        try:
            status = await asyncio.to_thread(_refresh_one, session_factory, season, block)
        except Exception:
            logger.exception("lab_nba_ratings_refresh: fit failed for %s block %s", season, block)
            status = "failed"
        counts[status] += 1
    return counts
