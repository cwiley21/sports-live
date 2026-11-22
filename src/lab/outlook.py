"""Lab blocks for the NFL pregame outlook (R-06): projection, adjusted ratings, market, drivers, track.

Learner notes.
* Everything here only READS rows that other jobs already stored (a weekly rating fit, odds snapshots,
  a finished backtest run). Nothing is fitted inside a web request (T-15-37), which is why this module
  imports no fitting code, no web layer and no bet-grading code (D-19 isolation).
* Each block degrades on its own: a game with no stored fit has no projection, but may still have a market
  line; a game with no odds has a projection and no market. A missing block is `None`, never an error.
* The outlook payload names the projected home margin `margin_home`. That is the same number the rating fit
  calls `margin_hat` (plan 06). `live_predictions.pred_margin` and `backtest_predictions.pred_margin` are a
  third name for it in the database. These are three layers (fit output, payload key, DB column), mapped once, here.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import bindparam, select, text

from src.analytics.nfl.windows import edge_verdict, standardise
from src.lab.availability import training_bound
from src.lab.baselines.market import no_vig_home
from src.lab.ratings.ridge_unit import PLAY_FILTER_SQL, UNIT_CASE_SQL, UNITS, project_game
from src.lab.ratings.points_total import project_total
from src.lab.ratings.store import latest_fit_for_game, latest_fit_id_for_game, load_total_model
from src.models import GameOdds, GameOddsHistory, LabRun, NflverseGame

MODEL_KEY = "nfl_gw_matchup_perf"
STRENGTH_Z = 0.5   # a "strength" or "weakness" is at least this many league standard deviations out
DRIVER_COUNT = 3
UNIT_LABELS = {"pass": "Pass", "rush": "Rush"}
_ODDS_LOOKBACK = 12  # newest history rows inspected for a usable moneyline pair

BLOCK_KEYS = ("adjusted", "adjusted_matchups", "projection", "market", "drivers", "track")


def strength_vs_weakness(off_z: float, def_z: float) -> Optional[str]:
    """'offense_over_defense' when a good offense meets a bad defense, 'defense_over_offense' for the
    reverse, else None. Both z-scores are oriented so higher is better for that unit."""
    if off_z >= STRENGTH_Z and def_z <= -STRENGTH_Z:
        return "offense_over_defense"
    if def_z >= STRENGTH_Z and off_z <= -STRENGTH_Z:
        return "defense_over_offense"
    return None


def _empty() -> dict:
    return {key: None for key in BLOCK_KEYS}


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo is not None else value


def _mean_sd(values) -> tuple[float, float]:
    vals = list(values)
    mean = sum(vals) / len(vals)
    return mean, math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))


def _rank(value: float, values, lower_better: bool) -> int:
    """1 + number of teams strictly better; ties share a rank."""
    return 1 + sum(1 for o in values if (o < value if lower_better else o > value))


# ---------------------------------------------------------------------------
# Adjusted ratings beside raw
# ---------------------------------------------------------------------------

def _raw_epa(db, season: int, cutoff: datetime, teams: tuple) -> dict:
    """{(team, unit, 'off'|'def'): (mean EPA/play, n plays)} before the fit cutoff, one aggregate query.

    Same play filter and unit split as the fit, so raw and adjusted describe the same plays.
    """
    cutoff_u = cutoff if cutoff.tzinfo is not None else cutoff.replace(tzinfo=timezone.utc)
    cutoff_u = training_bound(cutoff_u)  # the plays the fit itself was trained on
    day = _naive_utc(cutoff_u).replace(hour=0, minute=0, second=0, microsecond=0)
    sql = text(
        f"""
        SELECT p.posteam, p.defteam, {UNIT_CASE_SQL} AS unit, SUM(p.epa) AS epa_sum, COUNT(*) AS n
          FROM nflverse_plays p
          JOIN nflverse_games g ON g.game_id = p.game_id
         WHERE {PLAY_FILTER_SQL}
           AND g.season = :season
           AND ((g.kickoff_utc IS NOT NULL AND g.kickoff_utc < :cutoff)
             OR (g.kickoff_utc IS NULL AND g.gameday < :cutoff_day))
           AND (p.posteam IN :teams OR p.defteam IN :teams)
         GROUP BY 1, 2, 3
        """
    ).bindparams(bindparam("teams", expanding=True))
    acc: dict = {}
    rows = db.execute(sql, {"season": int(season), "cutoff": cutoff_u, "cutoff_day": day,
                            "teams": list(teams)}).all()
    for posteam, defteam, unit, epa_sum, n in rows:
        for team, side in ((posteam, "off"), (defteam, "def")):
            if team in teams:
                s, c = acc.get((team, unit, side), (0.0, 0))
                acc[(team, unit, side)] = (s + float(epa_sum), c + int(n))
    return {k: (s / c, c) for k, (s, c) in acc.items() if c}


def _adjusted_values(fit) -> dict:
    """{unit: {team: (off_value, def_value)}}: intercept plus coefficient, EPA/play against an average
    opponent. The defense value is EPA ALLOWED, so lower is better."""
    return {u: {t: (fit.intercept[u] + fit.off[u][t], fit.intercept[u] + fit.defense[u][t])
                for t in fit.teams} for u in UNITS}


def _adjusted_block(fit, adj: dict, raw: dict, sides: dict, codes: dict) -> dict:
    out: dict = {"rank_of": len(fit.teams), "n_games": fit.n_games, "cutoff": fit.cutoff_utc.isoformat()}
    for side, team in sides.items():
        units = []
        for unit in UNITS:
            offs = [v[0] for v in adj[unit].values()]
            defs = [v[1] for v in adj[unit].values()]
            off_v, def_v = adj[unit][team]
            raw_off = raw.get((team, unit, "off"))
            raw_def = raw.get((team, unit, "def"))
            units.append({
                "unit": unit, "label": UNIT_LABELS[unit],
                "off_adjusted": off_v, "off_raw": None if raw_off is None else raw_off[0],
                "off_rank": _rank(off_v, offs, lower_better=False),
                "off_n": None if raw_off is None else raw_off[1],
                "def_adjusted": def_v, "def_raw": None if raw_def is None else raw_def[0],
                "def_rank": _rank(def_v, defs, lower_better=True),
                "def_n": None if raw_def is None else raw_def[1],
            })
        out[side] = {"side": side, "abbr": codes[side], "units": units}
    return out


def _adjusted_matchups(adj: dict, sides: dict, codes: dict) -> list:
    """Away offense vs home defense and home offense vs away defense, for pass and rush."""
    stats = {}
    for unit in UNITS:
        o_mean, o_sd = _mean_sd(v[0] for v in adj[unit].values())
        d_mean, d_sd = _mean_sd(v[1] for v in adj[unit].values())
        stats[unit] = (o_mean, o_sd, d_mean, d_sd)
    rows = []
    for off_s, def_s in (("away", "home"), ("home", "away")):
        for unit in UNITS:
            o_mean, o_sd, d_mean, d_sd = stats[unit]
            off_v = adj[unit][sides[off_s]][0]
            def_v = adj[unit][sides[def_s]][1]
            off_z = standardise(off_v, o_mean, o_sd)
            def_z = -standardise(def_v, d_mean, d_sd)  # allowing less is better, so flip the sign
            verdict = edge_verdict(off_z, def_z)
            rows.append({
                "key": f"{off_s}_{unit}_off_vs_{def_s}_{unit}_def",
                "unit": unit, "topic": f"{unit} game",
                "label": (f"{codes[off_s]} {unit} offense vs {codes[def_s]} {unit} defense (adjusted)"),
                "offense_side": off_s, "defense_side": def_s,
                "offense_abbr": codes[off_s], "defense_abbr": codes[def_s],
                "off_value": off_v, "def_value": def_v, "off_z": off_z, "def_z": def_z,
                "gap": verdict["gap"], "verdict": verdict, "flag": strength_vs_weakness(off_z, def_z),
            })
    return rows


# ---------------------------------------------------------------------------
# Projection, drivers
# ---------------------------------------------------------------------------

_TOTAL_KEYS = ("total_pts", "home_pts", "away_pts", "total_lo", "total_hi")


def _total_fields(total: Optional[dict]) -> dict:
    """Projected-total fields from the STORED points model; all None when the fit carries none."""
    if total is None:
        return {k: None for k in _TOTAL_KEYS}
    return {"total_pts": total["total"], "home_pts": total["home_pts"], "away_pts": total["away_pts"],
            "total_lo": total["total_lo"], "total_hi": total["total_hi"]}


def _projection_block(fit, proj: dict, total: Optional[dict] = None) -> dict:
    return {
        **_total_fields(total),
        "model_key": MODEL_KEY,
        "margin_home": proj["margin_hat"],  # the one place margin_hat is renamed for the payload
        "margin_lo": proj["margin_lo"], "margin_hi": proj["margin_hi"],
        "p_home": proj["p_home"], "p_lo": proj["p_lo"], "p_hi": proj["p_hi"],
        "fit_cutoff": fit.cutoff_utc.isoformat(), "n_train_games": fit.n_train_games,
    }


def _drivers_block(proj: dict, sides: dict, codes: dict) -> list:
    """The DRIVER_COUNT contribution terms with the largest absolute points. `points` is on the home
    margin scale exactly as `project_game` returns it; `team_points` is the same number seen from
    `team_abbr`'s side (positive helps that team). `text` is filled by the caller (takeaways)."""
    terms = sorted(proj["contributions"], key=lambda t: (-abs(t["points"]), t["key"]))[:DRIVER_COUNT]
    out = []
    for term in terms:
        owner = "away" if term["key"].startswith("away_") else "home"
        other = "home" if owner == "away" else "away"
        out.append({
            "key": term["key"], "points": term["points"],
            "team_points": term["points"] if owner == "home" else -term["points"],
            "team_abbr": codes[owner], "opp_abbr": codes[other], "text": None,
        })
    return out


# ---------------------------------------------------------------------------
# Market and track record
# ---------------------------------------------------------------------------

def _market_block(db, espn_game_id: str, now: datetime, p_model: Optional[float]) -> Optional[dict]:
    """No-vig home probability from the newest usable odds snapshot at or before `now`, else the current
    game_odds row. edge_pp = 100 * (model - market).

    The total line comes from the current game_odds row when it was fetched at or before `now`, else from the newest
    history snapshot at or before `now` (SRV-WR-04: never a line from after `now`). A stored total is returned even
    when no moneyline pair exists (p_home_no_vig, prices and edge are then None). None only when both are missing."""
    now_n = _naive_utc(now)
    gid = str(espn_game_id)
    total_line = _finite(db.execute(
        select(GameOdds.total).where(GameOdds.game_id == gid, GameOdds.sport == "nfl",
                                     GameOdds.fetched_at <= now_n)).scalar())
    if total_line is None:
        total_line = _finite(db.execute(
            select(GameOddsHistory.total)
            .where(GameOddsHistory.game_id == gid, GameOddsHistory.sport == "nfl",
                   GameOddsHistory.fetched_at <= now_n, GameOddsHistory.total.is_not(None))
            .order_by(GameOddsHistory.fetched_at.desc(), GameOddsHistory.id.desc()).limit(1)).scalar())
    # total_line is information only: never feeds a model (T-15.1-70)
    candidates = list(db.execute(
        select(GameOddsHistory.home_ml_odds, GameOddsHistory.away_ml_odds, GameOddsHistory.source,
               GameOddsHistory.fetched_at)
        .where(GameOddsHistory.game_id == gid, GameOddsHistory.sport == "nfl",
               GameOddsHistory.fetched_at <= now_n)
        .order_by(GameOddsHistory.fetched_at.desc(), GameOddsHistory.id.desc())
        .limit(_ODDS_LOOKBACK)).all())
    current = db.execute(
        select(GameOdds.home_ml_odds, GameOdds.away_ml_odds, GameOdds.source, GameOdds.fetched_at)
        .where(GameOdds.game_id == gid, GameOdds.sport == "nfl")).first()
    if current is not None:
        candidates.append(current)
    for home_ml, away_ml, source, fetched_at in candidates:
        p_mkt = no_vig_home(home_ml, away_ml)
        if p_mkt is None:
            continue
        return {
            "p_home_no_vig": p_mkt, "ml_home": home_ml, "ml_away": away_ml, "source": source,
            "fetched_at": None if fetched_at is None else fetched_at.isoformat(),
            "edge_pp": None if p_model is None else 100.0 * (p_model - p_mkt),
            "total_line": total_line,
        }
    if total_line is not None:
        return {"p_home_no_vig": None, "ml_home": None, "ml_away": None, "source": None, "fetched_at": None,
                "edge_pp": None, "total_line": total_line}
    return None


def _track_block(db) -> Optional[dict]:
    """The latest finished backtest of the default NFL game-winner model, as stored by plan 09."""
    run = db.execute(
        select(LabRun).where(LabRun.kind == "backtest", LabRun.model_key == MODEL_KEY, LabRun.status == "done")
        .order_by(LabRun.finished_at.desc().nulls_last(), LabRun.id.desc()).limit(1)).scalar_one_or_none()
    if run is None:
        return None
    m = run.metrics_json or {}
    ci = m.get("skill_ci") or [None, None]
    lo, hi = _finite(ci[0]), _finite(ci[1])
    if lo is not None and lo > 0:
        beats: Optional[bool] = True
    elif hi is not None and hi < 0:
        beats = False
    else:
        beats = None
    return {
        "n": m.get("n_common"), "first_season": m.get("first_test_season"),
        "last_season": m.get("last_test_season"), "skill_vs_market": _finite(m.get("skill_vs_market")),
        "ci_lo": lo, "ci_hi": hi, "beats_market": beats, "run_id": run.id,
        "finished_at": None if run.finished_at is None else run.finished_at.isoformat(),
    }


def _finite(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def build_lab_outlook(db, espn_game_id, codes: dict, *, now: datetime) -> dict:
    """The R-06 blocks for one ESPN game: adjusted, adjusted_matchups, projection, market, drivers, track.

    `codes` maps "away" and "home" to display abbreviations. Reads stored rows only; every block is None
    when its data is missing, and nothing here raises for missing data.
    """
    out = _empty()
    gid = str(espn_game_id)
    out["track"] = _track_block(db)
    game = db.execute(select(NflverseGame).where(NflverseGame.espn == gid).limit(1)).scalar_one_or_none()
    p_model = None
    if game is not None and game.home_team and game.away_team:
        sides = {"away": game.away_team, "home": game.home_team}
        fit = latest_fit_for_game(db, game.game_id)
        proj = None if fit is None else project_game(fit, sides["home"], sides["away"])
        if fit is not None and proj is not None:
            adj = _adjusted_values(fit)
            raw = _raw_epa(db, game.season, fit.cutoff_utc, tuple(sides.values()))
            out["adjusted"] = _adjusted_block(fit, adj, raw, sides, codes)
            out["adjusted_matchups"] = _adjusted_matchups(adj, sides, codes)
            fit_id = latest_fit_id_for_game(db, game.game_id)
            total = project_total(None if fit_id is None else load_total_model(db, fit_id),
                                  sides["home"], sides["away"])
            out["projection"] = _projection_block(fit, proj, total)
            out["drivers"] = _drivers_block(proj, sides, codes)
            p_model = proj["p_home"]
    out["market"] = _market_block(db, gid, now, p_model)
    return out
