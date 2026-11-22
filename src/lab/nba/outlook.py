"""NBA matchup outlook: opponent-adjusted offense and defense per 100 possessions, pace, projection, market.

Learner notes.
* This module only READS. The ratings fit is stored by the leader-gated refresh job (src/lab/nba/ratings.py);
  a web request never fits anything (T-15.1-67). That is why nothing here imports a fitting function or
  scikit-learn, and a guard test checks it.
* Each block degrades on its own and is `None` when its inputs are missing: no stored fit means no adjusted
  ratings and no projection; no odds row means no market. Nothing here raises for missing data.
* Raw ratings are pooled sums (total points and possessions), never a mean of per-game ratings, over the same
  games the fit trained on (results known before the fit's training bound).
* Projection arithmetic. Expected possessions are the mean of the two teams' pace. Points for a side are
  `(intercept + home term if home + offense[team] + defense[opponent]) * possessions / 100`.
* The market total and probability are shown beside the projection with their source and time. They never
  feed a model (T-15.1-70).
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import select, text

from src.lab.availability import training_bound
from src.lab.baselines.market import no_vig_home
from src.lab.nba import REG_SEASON_TYPE, SPORT
from src.lab.nba.ratings import latest_nba_fit
from src.models import GameOdds

Z_80 = 1.2815515655446004  # two-sided 80 percent range, as the NFL projection uses

_GAME_SQL = text(
    "SELECT season, game_date, home_team_id, away_team_id, home_team_abbr, away_team_abbr FROM games "
    "WHERE sport = :sport AND espn_id = :espn_id AND season_type = :season_type"
)
_RAW_SQL = text(
    "SELECT team_id, SUM(pts), SUM(opp_pts), SUM(poss_game), COUNT(*) FROM nba_team_game "
    "WHERE season = :season AND season_type = :season_type AND team_id IN (:home, :away) "
    "AND game_date < :bound AND pts IS NOT NULL AND opp_pts IS NOT NULL AND poss_game > 0 "
    "GROUP BY team_id"
)


def _empty() -> dict:
    return {"adjusted": None, "projection": None, "market": None}


def _finite(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo is not None else value


def _raw(db, season: int, cutoff: datetime, home: str, away: str) -> dict:
    """{team_id: (points per 100, allowed per 100, n games)} pooled over games before the fit's training bound."""
    bound = _naive_utc(training_bound(cutoff))
    rows = db.execute(_RAW_SQL, {"season": season, "season_type": REG_SEASON_TYPE, "home": home, "away": away,
                                 "bound": bound}).fetchall()
    out = {}
    for team, pts, opp_pts, poss, n in rows:
        if poss and float(poss) > 0:
            out[str(team)] = (100.0 * float(pts) / float(poss), 100.0 * float(opp_pts) / float(poss), int(n))
    return out


def _team_block(params: dict, team: str, abbr: Optional[str], raw: dict) -> Optional[dict]:
    off, dfn = params["off"].get(team), params["def"].get(team)
    if off is None or dfn is None:
        return None
    base = params["intercept"]
    off_adj, def_adj = _finite(base + off), _finite(base + dfn)
    if off_adj is None or def_adj is None:
        return None
    r = raw.get(team)
    return {
        "team_id": team, "abbr": abbr,
        "off_rating_raw": None if r is None else r[0], "def_rating_raw": None if r is None else r[1],
        "net_rating_raw": None if r is None else r[0] - r[1],
        "off_rating_adj": off_adj, "def_rating_adj": def_adj, "net_rating_adj": off_adj - def_adj,
        "pace": _finite((params.get("pace") or {}).get(team)),
        "games": int((params.get("games") or {}).get(team, 0)) if r is None else r[2],
    }


def _projection(params: dict, home: str, away: str) -> Optional[dict]:
    pace = params.get("pace") or {}
    ph, pa = _finite(pace.get(home)), _finite(pace.get(away))
    off, dfn = params["off"], params["def"]
    if ph is None or pa is None or any(t not in off or t not in dfn for t in (home, away)):
        return None
    poss = (ph + pa) / 2.0
    base = params["intercept"]
    home_pts = (base + params["home"] + off[home] + dfn[away]) * poss / 100.0
    away_pts = (base + off[away] + dfn[home]) * poss / 100.0
    margin, total = home_pts - away_pts, home_pts + away_pts
    if not all(math.isfinite(v) for v in (home_pts, away_pts)):
        return None
    sd_m, sd_t = _finite(params.get("resid_sd_margin")), _finite(params.get("resid_sd_total"))
    return {
        "possessions": poss, "home_pts": home_pts, "away_pts": away_pts, "margin_home": margin, "total": total,
        "margin_lo": None if sd_m is None else margin - Z_80 * sd_m,
        "margin_hi": None if sd_m is None else margin + Z_80 * sd_m,
        "total_lo": None if sd_t is None else total - Z_80 * sd_t,
        "total_hi": None if sd_t is None else total + Z_80 * sd_t,
    }


def _market(db, espn_game_id: str) -> Optional[dict]:
    row = db.execute(
        select(GameOdds.total, GameOdds.home_ml_odds, GameOdds.away_ml_odds,
                                        GameOdds.source, GameOdds.fetched_at)
        .where(GameOdds.game_id == str(espn_game_id), GameOdds.sport == SPORT)).first()
    if row is None:
        return None
    total_line, p_home = _finite(row[0]), no_vig_home(row[1], row[2])
    if total_line is None and p_home is None:
        return None
    return {"total_line": total_line, "p_home_no_vig": p_home, "source": row[3],
            "fetched_at": None if row[4] is None else row[4].isoformat()}


def build_nba_outlook(db, espn_game_id: str, now: datetime) -> dict:
    """{adjusted, projection, market} for one ESPN NBA game; every block is None when its data is missing."""
    out = _empty()
    gid = str(espn_game_id)
    game = db.execute(_GAME_SQL, {"sport": SPORT, "espn_id": gid, "season_type": REG_SEASON_TYPE}).first()
    if game is None:
        return out
    season, _tip, home, away, home_abbr, away_abbr = game
    if season is not None and home and away:
        fit = latest_nba_fit(db, gid, now=now)
        if fit is not None:
            params = fit["params"]
            raw = _raw(db, int(season), fit["cutoff"], str(home), str(away))
            home_block = _team_block(params, str(home), home_abbr, raw)
            away_block = _team_block(params, str(away), away_abbr, raw)
            if home_block is not None and away_block is not None:
                out["adjusted"] = {"n_games": fit.get("n_games"), "cutoff": fit["cutoff"].isoformat(),
                                   "home": home_block, "away": away_block}
                out["projection"] = _projection(params, str(home), str(away))
    out["market"] = _market(db, gid)
    return out
