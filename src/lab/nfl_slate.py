"""Assembly of one NFL week for the public slate (plan 17-07).

Learner notes
-------------
* Three kinds of number can sit on a game row, and exactly one is ever shown:
    official  the live writer's row, written before kickoff (it also feeds the live record);
    replayed  a FINAL game the frozen backtest run covered, shown read-only and outside the live record;
    preview   what the writer would write right now, for a game that has not been played.
  Precedence is official > replayed > preview (`_pick_source`). A played game that has none of them shows its
  score and "No prediction was recorded for this game." and never a made-up number.
* Everything here is pure except `load_slate_inputs`, the one read function. The route calls it in a worker thread
  with its own short Session, closes the Session, then computes previews, then calls `build_slate`.
* Edge is "model minus market" for the picked side, in percentage points, rounded to one decimal. The 5.0 highlight
  is decided on the ROUNDED value so what the page prints and what it highlights always agree.
* The market number is de-vigged with `baselines.market.no_vig_home`, the project's single rule; a missing price
  gives None, never an invented figure. Nothing from a fit (coefficients, feature values) leaves this module:
  only the finished plain-words why line does.
"""
from __future__ import annotations


from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from sqlalchemy import text

from src.config.settings import settings
from src.lab import why as why_mod
from src.lab.baselines.market import no_vig_home
from src.lab.nfl_candidates import CANDIDATE_SEASONS, pooled_metrics
from src.lab.nfl_replay import replayed_rows
from src.nflverse.teams import TEAM_INFO, normalise_abbr

SOURCE_PREVIEW, SOURCE_OFFICIAL, SOURCE_REPLAYED = "preview", "official", "replayed"
HIGHLIGHT_POINTS = 5.0
BACKTEST_WINDOW = f"{CANDIDATE_SEASONS[0]}-{CANDIDATE_SEASONS[-1]}"

PREVIEW_HINT = "Preview: computed now from the current inputs. The official number is recorded shortly before kickoff."
PROVISIONAL_HELP = ("Provisional: fewer graded live games than needed to be reliable, so the backtest record is "
                    "shown alongside.")
PROVISIONAL_LABEL = "Provisional, backtest record only"
NO_PREDICTION_TEXT = "No prediction was recorded for this game."
# A game past kickoff whose final score is not stored yet (nflverse results refresh daily): a "computed now"
# preview would be misleading after kickoff, so the row shows no number and says why.
STARTED_TEXT = "Kicked off before an official prediction was recorded; the result appears once the final score is in."
TIE_TEXT = "Tied game: no winner to grade."

_NAMES = {info["abbr"]: info["name"] for info in TEAM_INFO.values()}

_GAMES_SQL = text(
    "SELECT game_id, espn, home_team, away_team, kickoff_utc, gameday, home_score, away_score "
    "FROM nflverse_games WHERE season = :season AND week = :week AND season_type IN ('REG', 'POST') "
    "ORDER BY COALESCE(kickoff_utc, gameday), game_id")
_OFFICIAL_SQL = text(
    "SELECT game_id, p_home, market_prob, fit_json, features_json FROM live_predictions "
    "WHERE model_version_id = :v AND game_id IN (SELECT game_id FROM nflverse_games "
    "WHERE season = :season AND week = :week)")
_ODDS_SQL = text("SELECT game_id, home_ml_odds, away_ml_odds FROM game_odds WHERE sport = 'nfl' AND game_id = ANY(:ids)")
_LIVE_RECORD_SQL = text(
    "SELECT lp.p_home, g.home_won FROM live_prediction_grades g "
    "JOIN live_predictions lp ON lp.id = g.prediction_id "
    "JOIN nflverse_games ng ON ng.game_id = lp.game_id "
    "WHERE lp.model_version_id = :v AND ng.season = :season")


def _finite_prob(x: Any) -> Optional[float]:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if 0.0 < f < 1.0 else None


def _iso(dt: Any) -> Optional[str]:
    return None if dt is None else dt.isoformat()


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, (str, bytes)):
        import json
        try:
            out = json.loads(value)
        except ValueError:
            return {}
        return out if isinstance(out, dict) else {}
    return {}


# ---------------------------------------------------------------------------
# the one read function
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _started(kickoff: Any, now: datetime) -> bool:
    if kickoff is None:
        return False
    if isinstance(kickoff, datetime):
        k = kickoff if kickoff.tzinfo else kickoff.replace(tzinfo=timezone.utc)
        return k <= now
    return False   # a bare gameday (date) is not precise enough to call a game started


def load_slate_inputs(db, version: Any, season: int, week: int, now: Optional[datetime] = None) -> dict:
    """Every DB read the slate needs, as plain data, in one short session (the caller closes it afterwards)."""
    now = now or _utcnow()
    games = []
    for r in db.execute(_GAMES_SQL, {"season": int(season), "week": int(week)}).fetchall():
        final = r.home_score is not None and r.away_score is not None
        games.append({
            "game_id": r.game_id, "espn_id": r.espn,
            "home": normalise_abbr(r.home_team) if r.home_team else None,
            "away": normalise_abbr(r.away_team) if r.away_team else None,
            "kickoff_utc": _iso(r.kickoff_utc) or _iso(r.gameday),
            "home_score": int(r.home_score) if final else None,
            "away_score": int(r.away_score) if final else None,
            "final": final,
            "started": (not final) and _started(r.kickoff_utc, now),
        })
    official = {}
    for r in db.execute(_OFFICIAL_SQL, {"v": int(version.id), "season": int(season), "week": int(week)}).fetchall():
        features = _as_dict(r.features_json)
        official[r.game_id] = {"p_home": float(r.p_home), "market_prob": r.market_prob,
                               "fit_json": _as_dict(r.fit_json), "values": _as_dict(features.get("values"))}
    final_ids = [g["game_id"] for g in games if g["final"]]
    replay = {r["game_id"]: r for r in replayed_rows(db, version, season, week, final_game_ids=final_ids)}
    espn_ids = [g["espn_id"] for g in games if g["espn_id"]]
    odds = {}
    if espn_ids:
        odds = {r.game_id: (r.home_ml_odds, r.away_ml_odds)
                for r in db.execute(_ODDS_SQL, {"ids": espn_ids}).fetchall()}
    graded = db.execute(_LIVE_RECORD_SQL, {"v": int(version.id), "season": int(season)}).fetchall()
    won = sum(1 for r in graded if (float(r.p_home) >= 0.5) == bool(r.home_won))
    backtest = None
    if getattr(version, "backtest_run_id", None) is not None:
        backtest = pooled_metrics(db, int(version.backtest_run_id))
    db.rollback()   # the reads are done; no transaction stays open
    return {"games": games, "official": official, "replay": replay, "odds": odds,
            "live": {"won": won, "lost": len(graded) - won, "n": len(graded)}, "backtest": backtest}


# ---------------------------------------------------------------------------
# pure assembly
# ---------------------------------------------------------------------------

def _pick_source(game: Mapping, inputs: Mapping, preview: Optional[Mapping]) -> Optional[str]:
    """The single source of a row's number: official, else replayed (final games), else preview (unplayed)."""
    if game["game_id"] in inputs["official"]:
        return SOURCE_OFFICIAL
    if game["final"] and game["game_id"] in inputs["replay"]:
        return SOURCE_REPLAYED
    if (not game["final"] and not game.get("started") and preview is not None
            and _finite_prob(preview.get("p_home")) is not None):
        return SOURCE_PREVIEW
    return None


def _why_line(game: Mapping, source: Optional[str], inputs: Mapping, preview: Optional[Mapping]) -> Optional[str]:
    parts = None
    if source == SOURCE_OFFICIAL:
        off = inputs["official"][game["game_id"]]
        if off["fit_json"].get("features") and off["values"]:
            parts = why_mod.logit_why(off["fit_json"], off["values"], game["home"] or "", game["away"] or "")
        if not parts and preview:
            parts = preview.get("why_parts")    # same inputs as the official row, e.g. the matchup model
    elif source == SOURCE_PREVIEW:
        parts = (preview or {}).get("why_parts")
    return why_mod.join_why(parts)


def _market_home(game: Mapping, source: Optional[str], inputs: Mapping) -> Optional[float]:
    if source == SOURCE_OFFICIAL:
        return _finite_prob(inputs["official"][game["game_id"]]["market_prob"])
    if source == SOURCE_REPLAYED:
        return _finite_prob(inputs["replay"][game["game_id"]]["p_market"])
    if source == SOURCE_PREVIEW and game["espn_id"] in inputs["odds"]:
        ml_home, ml_away = inputs["odds"][game["espn_id"]]
        return _finite_prob(no_vig_home(ml_home, ml_away))
    return None


def _p_home(game: Mapping, source: Optional[str], inputs: Mapping, preview: Optional[Mapping]) -> Optional[float]:
    if source == SOURCE_OFFICIAL:
        return float(inputs["official"][game["game_id"]]["p_home"])
    if source == SOURCE_REPLAYED:
        return float(inputs["replay"][game["game_id"]]["p_home"])
    if source == SOURCE_PREVIEW:
        return float(preview["p_home"])
    return None


def edge_fields(p_home: Optional[float], market_home: Optional[float]) -> dict:
    """pick side, win %, market % of that side, edge points (model minus market) and the 5.0 highlight."""
    if p_home is None:
        return {"pick_home": None, "win_pct": None, "market_pct": None, "edge_pts": None, "edge_highlight": False}
    pick_home = p_home >= 0.5
    win = 100.0 * (p_home if pick_home else 1.0 - p_home)
    market = None if market_home is None else 100.0 * (market_home if pick_home else 1.0 - market_home)
    edge = None if market is None else round(win - market, 1)
    return {"pick_home": pick_home, "win_pct": round(win, 1), "market_pct": None if market is None else round(market, 1),
            "edge_pts": edge, "edge_highlight": edge is not None and abs(edge) >= HIGHLIGHT_POINTS}


def _result(game: Mapping, source: Optional[str], pick_home: Optional[bool]) -> tuple[Optional[str], Optional[str]]:
    """(result, result_text). Previews are never graded; a final game without any number is explained, not graded."""
    if source is None:
        if game["final"]:
            return None, NO_PREDICTION_TEXT
        return (None, STARTED_TEXT) if game.get("started") else (None, None)
    if source == SOURCE_PREVIEW or not game["final"]:
        return "none", None
    if game["home_score"] == game["away_score"]:
        return "no_pick", TIE_TEXT
    home_won = game["home_score"] > game["away_score"]
    return ("correct" if home_won == pick_home else "missed"), None


def assemble_rows(inputs: Mapping, preview_map: Optional[Mapping]) -> list[dict]:
    preview_map = preview_map or {}
    rows = []
    for g in inputs["games"]:
        preview = preview_map.get(g["game_id"])
        source = _pick_source(g, inputs, preview)
        p_home = _p_home(g, source, inputs, preview)
        fields = edge_fields(p_home, _market_home(g, source, inputs))
        pick_home = fields.pop("pick_home")
        result, result_text = _result(g, source, pick_home)
        pick_abbr = None if pick_home is None else (g["home"] if pick_home else g["away"])
        rows.append({
            "game_id": g["game_id"], "espn_id": g["espn_id"],
            "away_abbr": g["away"], "away_name": _NAMES.get(g["away"] or "", g["away"]),
            "home_abbr": g["home"], "home_name": _NAMES.get(g["home"] or "", g["home"]),
            "kickoff_utc": g["kickoff_utc"], "status": "final" if g["final"] else "scheduled",
            "home_score": g["home_score"], "away_score": g["away_score"],
            "pick_abbr": pick_abbr, **fields,
            "why": _why_line(g, source, inputs, preview), "source": source,
            "result": result, "result_text": result_text,
        })
    return rows


def _pct(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(100.0 * float(x), 1)


def build_record(inputs: Mapping, disclosure: Optional[str] = None,
                 min_predictions: Optional[int] = None) -> dict:
    """The record strip: this season's official live record and the pooled 2023-25 backtest record."""
    floor = int(settings.lab_publish_min_predictions if min_predictions is None else min_predictions)
    live = inputs["live"]
    n = int(live["n"])
    provisional = n < floor
    bt = inputs.get("backtest") or {}
    return {
        "live": {"won": int(live["won"]), "lost": int(live["lost"]), "n": n,
                 "accuracy_pct": _pct(live["won"] / n) if n else None, "provisional": provisional, "empty": n == 0},
        "backtest": {"accuracy_pct": _pct(bt.get("accuracy")), "n": int(bt.get("n") or 0), "skill": bt.get("skill"),
                     "window": BACKTEST_WINDOW, "provisional_label": PROVISIONAL_LABEL if provisional else None},
        "disclosure": disclosure,
    }


def build_slate(inputs: Mapping, preview_map: Optional[Mapping], *, disclosure: Optional[str] = None,
                min_predictions: Optional[int] = None) -> dict:
    """{"rows": [...], "record": {...}, "preview_hint", "provisional_help"} (copy owned by the server)."""
    return {"rows": assemble_rows(inputs, preview_map), "record": build_record(inputs, disclosure, min_predictions),
            "preview_hint": PREVIEW_HINT, "provisional_help": PROVISIONAL_HELP}


def needs_preview(inputs: Mapping) -> bool:
    """True when at least one game could still show a preview (unplayed and without an official row)."""
    return any(not g["final"] and not g.get("started") and g["game_id"] not in inputs["official"]
               for g in inputs["games"])
