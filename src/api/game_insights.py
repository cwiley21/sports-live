"""Read-only public insight endpoints over stored Postgres data.

DB-only: zero external provider calls, zero writes, no restricted-source values.
Serves:
  GET /analytics/scores-context?game_ids=...
  GET /analytics/nfl/games/{espn_game_id}/context
  GET /analytics/nfl/games/{espn_game_id}/win-prob
  GET /analytics/nfl/teams/{team_abbr}/rating-trajectory
  GET /analytics/props/insights?sport=nfl|nba&game_id=...
  GET /analytics/models/lab
"""
from __future__ import annotations

import logging
import math
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.core.database import get_db
from src.nflverse.teams import normalise_abbr

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/analytics", tags=["game-insights"])

CACHE_SHORT = "public, max-age=60"
CACHE_MED = "public, max-age=300"

_HUMAN_MODELS: dict[str, tuple[str, str]] = {
    "nfl_gw_logit_perf": (
        "NFL Win Probability",
        "Team efficiency, opponent-adjusted ratings, rest and home field",
    ),
    "nfl_gw_logit_wx_perf": (
        "NFL Win Probability (Weather)",
        "Team efficiency, rest, home field and kickoff weather forecast",
    ),
    "nfl_gw_matchup_perf": (
        "NFL Matchup Power",
        "Opponent-adjusted passing and rushing EPA unit ratings",
    ),
    "nfl_gw_blended": (
        "NFL Market Blend",
        "Win probability model blended with the opening sportsbook line",
    ),
    "nba_gw_logit_perf": (
        "NBA Win Probability",
        "Elo, net rating, recent form, rest differential and back-to-backs",
    ),
}

_TARGET_LABELS: dict[str, str] = {
    "home_win": "Win Probability",
    "home_margin": "Spread Projection",
    "total_points": "Point Total",
    "player_stat": "Player Projection",
}


def _friendly_model(model_key: str, sport: Optional[str], target: Optional[str]) -> tuple[str, str]:
    if model_key in _HUMAN_MODELS:
        return _HUMAN_MODELS[model_key]
    sp = (sport or "").upper()
    tgt = _TARGET_LABELS.get(target or "", (target or "model").replace("_", " ").title())
    name = f"{sp} {tgt}".strip() if sp else tgt
    summary = "Walk-forward evaluated prediction model"
    if target == "total_points":
        summary = "Matchup margin, recent team EPA and forecast wind"
    elif target == "home_margin":
        summary = "Projected home point margin from team ratings and rest"
    return name, summary


def _implied_prob_pct(ml: Optional[int]) -> Optional[float]:
    if ml is None or ml == 0:
        return None
    if ml < 0:
        return round(100.0 * abs(ml) / (abs(ml) + 100.0), 1)
    return round(100.0 * 100.0 / (ml + 100.0), 1)


def _norm_team(sport: str, abbr: Optional[str]) -> str:
    code = (abbr or "").strip().upper()
    if not code:
        return ""
    return normalise_abbr(code) if sport == "nfl" else code


def _prop_stat_col(sport: str, stat_type: str) -> Optional[str]:
    """Map prop stat_type to player_game_stats column for deterministic historical hit-rates."""
    if sport == "nfl":
        return {
            "player_pass_yds": "pass_yds",
            "player_pass_tds": "pass_td",
            "player_pass_completions": "pass_cmp",
            "player_pass_attempts": "pass_att",
            "player_pass_interceptions": "pass_int",
            "player_rush_yds": "rush_yds",
            "player_rush_tds": "rush_td",
            "player_rush_attempts": "rush_att",
            "player_reception_yds": "rec_yds",
            "player_receptions": "rec",
            "player_tds_over": "rush_td",
        }.get(stat_type)
    if sport == "nba":
        return {
            "player_points": "pts",
            "player_rebounds": "reb",
            "player_assists": "ast",
            "player_threes": "fg3m",
            "player_steals": "stl",
            "player_blocks": "blk",
        }.get(stat_type)
    if sport == "mlb":
        return {
            "batter_hits": "bat_h",
            "pitcher_strikeouts": "pit_k",
        }.get(stat_type)
    return None


def _empty_trend_bucket() -> dict[str, int]:
    return {"games": 0, "ats_w": 0, "ats_l": 0, "ats_p": 0, "ou_o": 0, "ou_u": 0, "ou_p": 0}


def _format_trend_bucket(b: dict[str, int]) -> dict:
    ats_dec = b["ats_w"] + b["ats_l"]
    ou_dec = b["ou_o"] + b["ou_u"]
    return {
        "games": b["games"],
        "ats": {
            "w": b["ats_w"],
            "l": b["ats_l"],
            "p": b["ats_p"],
            "pct": round(100.0 * b["ats_w"] / ats_dec, 1) if ats_dec else None,
        },
        "ou": {
            "o": b["ou_o"],
            "u": b["ou_u"],
            "p": b["ou_p"],
            "over_pct": round(100.0 * b["ou_o"] / ou_dec, 1) if ou_dec else None,
        },
    }


def _compute_nfl_team_trends(
    db: Session,
    team_abbr: Optional[str],
    cur_season: Optional[int],
    cur_week: Optional[int],
    cur_game_id: str,
) -> Optional[dict]:
    team = _norm_team("nfl", team_abbr)
    if not team or cur_season is None:
        return None
    min_season = cur_season - 2
    rows = db.execute(
        text(
            """
            SELECT game_id, season, week, home_team, away_team, home_score, away_score,
                   spread_line, home_spread, total_line, roof, home_rest, away_rest
            FROM nflverse_games
            WHERE (home_team = :team OR away_team = :team)
              AND season BETWEEN :min_s AND :cur_s
              AND season_type IN ('REG', 'POST')
              AND home_score IS NOT NULL AND away_score IS NOT NULL
              AND game_id <> :cur_gid
              AND (season < :cur_s OR :cur_w IS NULL OR week IS NULL OR week < :cur_w)
            ORDER BY season DESC, week DESC
            """
        ),
        {
            "team": team,
            "min_s": min_season,
            "cur_s": cur_season,
            "cur_w": cur_week,
            "cur_gid": cur_game_id,
        },
    ).mappings().all()

    cur_rows = [r for r in rows if int(r["season"]) == cur_season]
    if len(cur_rows) >= 4:
        used_rows = cur_rows
        season_span = str(cur_season)
    else:
        used_rows = list(rows)
        if not used_rows:
            return None
        seasons_present = sorted({int(r["season"]) for r in used_rows})
        season_span = (
            str(seasons_present[0])
            if len(seasons_present) == 1
            else f"{seasons_present[0]}–{seasons_present[-1]}"
        )

    split_keys = ("home", "away", "favorite", "underdog", "dome", "outdoors", "rest_edge", "short_rest")
    buckets: dict[str, dict[str, int]] = {"overall": _empty_trend_bucket()}
    for k in split_keys:
        buckets[k] = _empty_trend_bucket()

    for r in used_rows:
        is_home = _norm_team("nfl", r["home_team"]) == team
        t_score = int(r["home_score"] if is_home else r["away_score"])
        o_score = int(r["away_score"] if is_home else r["home_score"])
        margin = t_score - o_score

        hs_raw = r["home_spread"] if r["home_spread"] is not None else (
            -float(r["spread_line"]) if r["spread_line"] is not None else None
        )
        team_spread = (float(hs_raw) if is_home else -float(hs_raw)) if hs_raw is not None else None
        ats_res: Optional[str] = None
        if team_spread is not None:
            diff = margin + team_spread
            ats_res = "w" if diff > 1e-6 else ("l" if diff < -1e-6 else "p")

        ou_res: Optional[str] = None
        if r["total_line"] is not None:
            tot = t_score + o_score
            tl = float(r["total_line"])
            ou_res = "o" if tot > tl + 1e-6 else ("u" if tot < tl - 1e-6 else "p")

        active = ["overall", "home" if is_home else "away"]
        if team_spread is not None:
            if team_spread < -1e-6:
                active.append("favorite")
            elif team_spread > 1e-6:
                active.append("underdog")

        roof = (r["roof"] or "").strip().lower()
        if roof in ("dome", "closed"):
            active.append("dome")
        elif roof in ("outdoors", "open"):
            active.append("outdoors")

        t_rest = r["home_rest"] if is_home else r["away_rest"]
        o_rest = r["away_rest"] if is_home else r["home_rest"]
        if t_rest is not None and o_rest is not None and int(t_rest) > int(o_rest):
            active.append("rest_edge")
        if t_rest is not None and int(t_rest) <= 6:
            active.append("short_rest")

        for k in active:
            b = buckets[k]
            b["games"] += 1
            if ats_res == "w":
                b["ats_w"] += 1
            elif ats_res == "l":
                b["ats_l"] += 1
            elif ats_res == "p":
                b["ats_p"] += 1
            if ou_res == "o":
                b["ou_o"] += 1
            elif ou_res == "u":
                b["ou_u"] += 1
            elif ou_res == "p":
                b["ou_p"] += 1

    return {
        "team": team,
        "season_span": season_span,
        "games": len(used_rows),
        "overall": _format_trend_bucket(buckets["overall"]),
        "splits": {k: _format_trend_bucket(buckets[k]) for k in split_keys},
    }


@router.get("/scores-context")
def get_scores_context(
    response: Response,
    game_ids: str = Query("", description="Comma-separated ESPN game ids"),
    db: Session = Depends(get_db),
):
    """Lightweight per-game enrichment for /scores: line movement, weather, rest edge."""
    response.headers["Cache-Control"] = CACHE_SHORT
    ids = [g.strip() for g in game_ids.split(",") if g.strip() and g.strip().isalnum()][:60]
    if not ids:
        return {"games": {}}

    out: dict[str, dict] = {gid: {} for gid in ids}

    # Odds movement from game_odds_history
    odds_rows = db.execute(
        text(
            """
            SELECT game_id, spread, total, fetched_at
            FROM game_odds_history
            WHERE game_id = ANY(:ids)
            ORDER BY game_id, fetched_at ASC
            """
        ),
        {"ids": ids},
    ).mappings().all()
    by_game: dict[str, list] = {}
    for r in odds_rows:
        by_game.setdefault(r["game_id"], []).append(r)
    for gid, rows in by_game.items():
        if len(rows) >= 2:
            open_s, curr_s = rows[0]["spread"], rows[-1]["spread"]
            open_t, curr_t = rows[0]["total"], rows[-1]["total"]
            out[gid]["spread_move"] = round(float(curr_s) - float(open_s), 1) if open_s is not None and curr_s is not None else None
            out[gid]["total_move"] = round(float(curr_t) - float(open_t), 1) if open_t is not None and curr_t is not None else None

    # NFL venue/rest + weather
    ng_rows = db.execute(
        text(
            """
            SELECT espn, game_id, home_team, away_team, roof, home_rest, away_rest
            FROM nflverse_games
            WHERE espn = ANY(:ids)
            """
        ),
        {"ids": ids},
    ).mappings().all()
    nv_to_espn = {r["game_id"]: r["espn"] for r in ng_rows if r["game_id"] and r["espn"]}
    for r in ng_rows:
        gid = r["espn"]
        hr, ar = r["home_rest"], r["away_rest"]
        if hr is not None and ar is not None and hr != ar:
            adv_team = r["home_team"] if hr > ar else r["away_team"]
            out[gid]["rest_edge"] = f"{adv_team} +{abs(int(hr) - int(ar))}d"
        if r["roof"]:
            out[gid]["roof"] = r["roof"]

    if nv_to_espn:
        wx_rows = db.execute(
            text(
                """
                SELECT DISTINCT ON (game_id) game_id, temp_f, wind_mph, precip_prob, lead_label
                FROM weather_forecasts
                WHERE game_id = ANY(:nvids)
                ORDER BY game_id, available_at DESC
                """
            ),
            {"nvids": list(nv_to_espn.keys())},
        ).mappings().all()
        for w in wx_rows:
            espn = nv_to_espn.get(w["game_id"])
            if espn:
                out[espn]["weather"] = {
                    "temp_f": float(w["temp_f"]) if w["temp_f"] is not None else None,
                    "wind_mph": float(w["wind_mph"]) if w["wind_mph"] is not None else None,
                    "precip_prob": float(w["precip_prob"]) if w["precip_prob"] is not None else None,
                    "lead_label": w["lead_label"],
                }

    return {"games": {k: v for k, v in out.items() if v}}


@router.get("/nfl/games/{espn_game_id}/context")
def get_nfl_game_context(
    response: Response,
    espn_game_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]{1,40}$"),
    db: Session = Depends(get_db),
):
    """Venue, weather forecast, rest days, odds history, and injury progression for one NFL game."""
    response.headers["Cache-Control"] = CACHE_SHORT

    game = db.execute(
        text(
            """
            SELECT game_id, espn, season, week, home_team, away_team,
                   roof, surface, stadium_id, div_game, home_rest, away_rest,
                   spread_line, total_line
            FROM nflverse_games
            WHERE espn = :espn
            ORDER BY season DESC
            LIMIT 1
            """
        ),
        {"espn": espn_game_id},
    ).mappings().first()

    weather = None
    h2h: list[dict] = []
    injuries: list[dict] = []

    if game:
        wx = db.execute(
            text(
                """
                SELECT lead_label, temp_f, wind_mph, precip_prob, source, forecast_for
                FROM weather_forecasts
                WHERE game_id = :nv
                ORDER BY available_at DESC
                LIMIT 1
                """
            ),
            {"nv": game["game_id"]},
        ).mappings().first()
        if wx:
            weather = {
                "lead_label": wx["lead_label"],
                "temp_f": float(wx["temp_f"]) if wx["temp_f"] is not None else None,
                "wind_mph": float(wx["wind_mph"]) if wx["wind_mph"] is not None else None,
                "precip_prob": float(wx["precip_prob"]) if wx["precip_prob"] is not None else None,
                "source": wx["source"],
            }

        h2h_rows = db.execute(
            text(
                """
                SELECT season, week, away_team, home_team, away_score, home_score
                FROM nflverse_games
                WHERE ((home_team = :h AND away_team = :a) OR (home_team = :a AND away_team = :h))
                  AND home_score IS NOT NULL AND away_score IS NOT NULL
                  AND game_id <> :cur
                ORDER BY season DESC, week DESC
                LIMIT 5
                """
            ),
            {"h": game["home_team"], "a": game["away_team"], "cur": game["game_id"]},
        ).mappings().all()
        h2h = [dict(r) for r in h2h_rows]

        teams = [t for t in (game["away_team"], game["home_team"]) if t]
        if teams:
            snap_rows = db.execute(
                text(
                    """
                    SELECT p.name, s.position_abbr, s.team_abbr, s.injury_status, s.injury_detail, s.snapshot_at
                    FROM player_status_snapshots s
                    JOIN players p ON p.id = s.player_id
                    WHERE s.team_abbr = ANY(:teams)
                      AND s.injury_status IS NOT NULL
                      AND lower(s.injury_status) <> 'active'
                    ORDER BY s.snapshot_at DESC
                    LIMIT 200
                    """
                ),
                {"teams": teams},
            ).mappings().all()
            grouped: dict[tuple[str, str], list[dict]] = {}
            for s in snap_rows:
                key = (str(s["name"]), str(s["team_abbr"]))
                grouped.setdefault(key, []).append(
                    {
                        "status": str(s["injury_status"]),
                        "detail": str(s["injury_detail"] or ""),
                        "pos": str(s["position_abbr"] or ""),
                        "date": str(s["snapshot_at"])[5:10],
                    }
                )
            for (name, team), hist in list(grouped.items())[:8]:
                # Keep chronological order and collapse consecutive duplicate statuses
                chron = list(reversed(hist))
                compact: list[dict] = []
                for item in chron:
                    if not compact or compact[-1]["status"] != item["status"] or compact[-1]["date"] != item["date"]:
                        compact.append(item)
                injuries.append(
                    {
                        "name": name,
                        "team": team,
                        "pos": hist[0]["pos"],
                        "detail": hist[0]["detail"] if hist[0]["detail"] != "Not Specified" else "",
                        "history": compact[-4:],
                    }
                )

    odds_rows = db.execute(
        text(
            """
            SELECT fetched_at, spread, home_ml_odds, away_ml_odds, total
            FROM game_odds_history
            WHERE game_id = :espn
            ORDER BY fetched_at ASC
            LIMIT 40
            """
        ),
        {"espn": espn_game_id},
    ).mappings().all()
    odds_history = [
        {
            "t": r["fetched_at"].strftime("%m/%d %H:%M") if r["fetched_at"] else "",
            "spread": float(r["spread"]) if r["spread"] is not None else None,
            "home_ml": r["home_ml_odds"],
            "away_ml": r["away_ml_odds"],
            "home_implied": _implied_prob_pct(r["home_ml_odds"]),
            "total": float(r["total"]) if r["total"] is not None else None,
        }
        for r in odds_rows
    ]

    odds_summary = None
    if odds_history:
        first, last = odds_history[0], odds_history[-1]
        odds_summary = {
            "open_spread": first["spread"],
            "curr_spread": last["spread"],
            "spread_delta": round(last["spread"] - first["spread"], 1)
            if first["spread"] is not None and last["spread"] is not None
            else None,
            "open_home_ml": first["home_ml"],
            "curr_home_ml": last["home_ml"],
            "open_away_ml": first["away_ml"],
            "curr_away_ml": last["away_ml"],
            "implied_delta_pp": round(last["home_implied"] - first["home_implied"], 1)
            if first["home_implied"] is not None and last["home_implied"] is not None
            else None,
            "open_total": first["total"],
            "curr_total": last["total"],
            "total_delta": round(last["total"] - first["total"], 1)
            if first["total"] is not None and last["total"] is not None
            else None,
        }

    team_trends = None
    if game:
        team_trends = {
            "away": _compute_nfl_team_trends(
                db, game["away_team"], game["season"], game["week"], str(game["game_id"])
            ),
            "home": _compute_nfl_team_trends(
                db, game["home_team"], game["season"], game["week"], str(game["game_id"])
            ),
        }

    return {
        "venue": {
            "roof": game["roof"],
            "surface": game["surface"],
            "stadium_id": game["stadium_id"],
            "div_game": bool(game["div_game"]) if game["div_game"] is not None else False,
            "home_team": game["home_team"],
            "away_team": game["away_team"],
            "home_rest": game["home_rest"],
            "away_rest": game["away_rest"],
        }
        if game
        else None,
        "weather": weather,
        "odds_history": odds_history,
        "odds_summary": odds_summary,
        "injuries": injuries,
        "h2h": h2h,
        "team_trends": team_trends,
    }


@router.get("/nfl/teams/{team_abbr}/rating-trajectory")
def get_nfl_team_rating_trajectory(
    response: Response,
    team_abbr: str = Path(..., pattern=r"^[A-Za-z]{2,4}$"),
    season: Optional[int] = Query(None, ge=1999, le=2100),
    db: Session = Depends(get_db),
):
    """Weekly opponent-adjusted ridge_epa trajectory (pass/rush off & def + combined net EPA)."""
    response.headers["Cache-Control"] = CACHE_MED
    team = _norm_team("nfl", team_abbr)

    season_rows = db.execute(
        text(
            """
            SELECT DISTINCT rf.season
            FROM rating_fits rf
            JOIN rating_values rv ON rv.fit_id = rf.id
            WHERE rf.sport = 'nfl' AND rf.kind = 'ridge_epa' AND rv.team = :team
            ORDER BY rf.season DESC
            """
        ),
        {"team": team},
    ).fetchall()
    seasons = [int(r[0]) for r in season_rows]
    if not seasons:
        return {"team": team, "season": season, "seasons": [], "points": [], "summary": None}

    target_season = season if season is not None else seasons[0]
    if target_season not in seasons:
        return {"team": team, "season": target_season, "seasons": seasons, "points": [], "summary": None}

    val_rows = db.execute(
        text(
            """
            SELECT rf.week, rv.team, rv.unit, rv.off_value, rv.def_value
            FROM rating_fits rf
            JOIN rating_values rv ON rv.fit_id = rf.id
            WHERE rf.sport = 'nfl' AND rf.kind = 'ridge_epa' AND rf.season = :season
            ORDER BY rf.week ASC, rv.team ASC
            """
        ),
        {"season": target_season},
    ).mappings().all()

    by_week: dict[int, dict[str, dict[str, tuple[float, float]]]] = {}
    for r in val_rows:
        wk = int(r["week"])
        tcode = _norm_team("nfl", r["team"])
        unit = str(r["unit"])
        by_week.setdefault(wk, {}).setdefault(tcode, {})[unit] = (float(r["off_value"]), float(r["def_value"]))

    points: list[dict] = []
    for wk in sorted(by_week.keys()):
        teams_map = by_week[wk]
        if team not in teams_map:
            continue
        week_nets: dict[str, float] = {}
        for tcode, units in teams_map.items():
            nets: list[float] = []
            if "pass" in units:
                nets.append(units["pass"][0] - units["pass"][1])
            if "rush" in units:
                nets.append(units["rush"][0] - units["rush"][1])
            if nets:
                week_nets[tcode] = sum(nets) / len(nets)
        if team not in week_nets:
            continue
        ranked = sorted(week_nets.keys(), key=lambda c: (-week_nets[c], c))
        rank_map = {c: idx + 1 for idx, c in enumerate(ranked)}
        t_units = teams_map[team]
        p_off, p_def = t_units.get("pass", (None, None))
        r_off, r_def = t_units.get("rush", (None, None))
        points.append(
            {
                "week": wk,
                "label": f"W{wk}",
                "pass_off": round(p_off, 4) if p_off is not None else None,
                "pass_def": round(p_def, 4) if p_def is not None else None,
                "rush_off": round(r_off, 4) if r_off is not None else None,
                "rush_def": round(r_def, 4) if r_def is not None else None,
                "net_epa": round(week_nets[team], 4),
                "net_rank": rank_map[team],
                "rank_of": len(week_nets),
            }
        )

    summary = None
    if points:
        latest = points[-1]
        prev = points[-5] if len(points) >= 5 else (points[0] if len(points) >= 2 else None)
        summary = {
            "current_week": latest["week"],
            "current_net_epa": latest["net_epa"],
            "current_rank": latest["net_rank"],
            "rank_of": latest["rank_of"],
            "compare_week": prev["week"] if prev else None,
            "net_delta_4w": round(latest["net_epa"] - prev["net_epa"], 4) if prev else None,
            "rank_delta_4w": (prev["net_rank"] - latest["net_rank"]) if prev else None,
        }

    return {
        "team": team,
        "season": target_season,
        "seasons": seasons,
        "points": points,
        "summary": summary,
    }


@router.get("/nfl/games/{espn_game_id}/win-prob")
def get_nfl_game_win_prob(
    response: Response,
    espn_game_id: str = Path(..., pattern=r"^[A-Za-z0-9_-]{1,40}$"),
    db: Session = Depends(get_db),
):
    """Play-by-play win probability series and highest-leverage WPA/EPA swings for one NFL game."""
    response.headers["Cache-Control"] = CACHE_MED

    game = db.execute(
        text(
            """
            SELECT game_id, home_team, away_team
            FROM nflverse_games
            WHERE espn = :espn
            ORDER BY season DESC
            LIMIT 1
            """
        ),
        {"espn": espn_game_id},
    ).mappings().first()
    if not game:
        return {"available": False, "plays": [], "swings": [], "peak_home_wp": None, "start_home_wp": None}

    rows = db.execute(
        text(
            """
            SELECT play_id, qtr, game_seconds_remaining, home_team, posteam,
                   play_type, yards_gained, wp, wpa, epa, fixed_drive, fixed_drive_result
            FROM nflverse_plays
            WHERE game_id = :nv AND wp IS NOT NULL AND posteam IS NOT NULL
            ORDER BY play_id ASC
            """
        ),
        {"nv": game["game_id"]},
    ).mappings().all()
    if not rows:
        return {"available": False, "plays": [], "swings": [], "peak_home_wp": None, "start_home_wp": None}

    plays: list[dict] = []
    drives_map: dict[int, dict] = {}
    for i, p in enumerate(rows):
        wp = float(p["wp"])
        home_wp = wp if p["posteam"] == p["home_team"] else (1.0 - wp)
        home_wp_pct = round(max(0.0, min(100.0, home_wp * 100.0)), 1)
        wpa_pct = round(float(p["wpa"] or 0.0) * 100.0, 1)
        epa_val = round(float(p["epa"] or 0.0), 2)
        yds = int(p["yards_gained"]) if p["yards_gained"] is not None else 0
        plays.append(
            {
                "idx": i,
                "qtr": int(p["qtr"]) if p["qtr"] is not None else 1,
                "sec_rem": float(p["game_seconds_remaining"]) if p["game_seconds_remaining"] is not None else None,
                "home_wp": home_wp_pct,
                "wpa": wpa_pct,
                "epa": epa_val,
                "team": str(p["posteam"] or ""),
                "play_type": str(p["play_type"] or ""),
                "yards_gained": yds,
            }
        )
        dnum = p["fixed_drive"]
        if dnum is not None:
            d = drives_map.setdefault(
                int(dnum),
                {
                    "drive": int(dnum),
                    "team": str(p["posteam"] or ""),
                    "result": str(p["fixed_drive_result"] or ""),
                    "yards": 0,
                    "plays": 0,
                },
            )
            d["yards"] += yds
            d["plays"] += 1
            if p["fixed_drive_result"]:
                d["result"] = str(p["fixed_drive_result"])

    swings = sorted(plays, key=lambda x: abs(x["wpa"]), reverse=True)[:6]
    drives = [drives_map[k] for k in sorted(drives_map.keys())][:16]
    home_wps = [p["home_wp"] for p in plays]
    return {
        "available": True,
        "home_team": game["home_team"],
        "away_team": game["away_team"],
        "start_home_wp": home_wps[0],
        "peak_home_wp": max(home_wps),
        "low_home_wp": min(home_wps),
        "plays": plays,
        "swings": swings,
        "drives": drives,
    }


@router.get("/props/insights")
def get_props_insights(
    response: Response,
    sport: Literal["nfl", "nba", "mlb"] = Query("nfl"),
    game_id: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """Per-prop line movement, L5/Season hit-rates, opponent defense rank vs position, and H2H avg."""
    response.headers["Cache-Control"] = CACHE_SHORT
    params: dict = {"sport": sport}
    where_game = ""
    where_prop_game = ""
    if game_id and game_id.isalnum():
        where_game = "AND game_id = :gid"
        where_prop_game = "AND pp.game_id = :gid"
        params["gid"] = game_id

    hist_rows = db.execute(
        text(
            f"""
            SELECT game_id, player_name, stat_type, line, price, fetched_at
            FROM player_prop_history
            WHERE sport = :sport {where_game}
            ORDER BY fetched_at ASC
            """
        ),
        params,
    ).mappings().all()

    by_key: dict[str, list] = {}
    for r in hist_rows:
        k = f"{r['game_id']}|{r['player_name']}|{r['stat_type']}"
        by_key.setdefault(k, []).append(r)

    insights: dict[str, dict] = {}
    for k, rows in by_key.items():
        if len(rows) >= 2:
            op = float(rows[0]["line"])
            cu = float(rows[-1]["line"])
            insights[k] = {
                "open_line": op,
                "curr_line": cu,
                "line_delta": round(cu - op, 1),
                "snapshots": len(rows),
            }

    # Add deterministic L5/season hit-rates, opponent defense rank, and H2H averages
    prop_rows = db.execute(
        text(
            f"""
            SELECT pp.game_id, pp.player_name, pp.team, pp.stat_type, pp.line,
                   g.home_team_id, g.home_team_abbr, g.away_team_id, g.away_team_abbr
            FROM player_props pp
            LEFT JOIN games g ON g.espn_id = pp.game_id AND g.sport = pp.sport
            WHERE pp.sport = :sport AND pp.line > 0 {where_prop_game}
            ORDER BY pp.id ASC
            LIMIT 2500
            """
        ),
        params,
    ).mappings().all()

    if sport in ("nfl", "nba", "mlb") and prop_rows:
        names = list({r["player_name"] for r in prop_rows if r["player_name"]})
        player_meta: dict[str, dict] = {}
        log_by_name: dict[str, list] = {}
        if names:
            p_rows = db.execute(
                text(
                    """
                    SELECT name, position_abbr, current_team_id, current_team_abbr
                    FROM players
                    WHERE sport = :sport AND name = ANY(:names)
                    ORDER BY (current_team_id IS NOT NULL) DESC, (position_abbr IS NOT NULL) DESC, id DESC
                    """
                ),
                {"sport": sport, "names": names},
            ).mappings().all()
            for pr_meta in p_rows:
                nm = str(pr_meta["name"])
                if nm not in player_meta:
                    player_meta[nm] = dict(pr_meta)

            logs = db.execute(
                text(
                    """
                    SELECT p.name AS name, s.season, s.game_date,
                           s.team_id, s.team_abbr, s.opponent_team_id, s.opponent_abbr,
                           s.pass_yds, s.pass_td, s.pass_cmp, s.pass_att, s.pass_int,
                           s.rush_yds, s.rush_td, s.rush_att, s.rec_yds, s.rec,
                           s.pts, s.reb, s.ast, s.fg3m, s.stl, s.blk, s.bat_h, s.pit_k
                    FROM player_game_stats s
                    JOIN players p ON p.id = s.player_id
                    WHERE s.sport = :sport
                      AND p.name = ANY(:names)
                      AND coalesce(s.did_not_play, false) = false
                      AND coalesce(s.season_type, 2) IN (2, 3)
                    ORDER BY s.season DESC, s.game_date DESC
                    LIMIT 10000
                    """
                ),
                {"sport": sport, "names": names},
            ).mappings().all()
            for row in logs:
                log_by_name.setdefault(str(row["name"]), []).append(row)

        # Pick current season for defense ranks (preferring a season with >=20 active teams)
        season_counts = db.execute(
            text(
                """
                SELECT season, COUNT(DISTINCT opponent_team_id) AS n_teams
                FROM player_game_stats
                WHERE sport = :sport
                  AND coalesce(did_not_play, false) = false
                  AND coalesce(season_type, 2) IN (2, 3)
                  AND opponent_team_id IS NOT NULL
                GROUP BY season
                ORDER BY season DESC
                LIMIT 2
                """
            ),
            {"sport": sport},
        ).mappings().all()
        rank_season: Optional[int] = None
        if season_counts:
            big = [int(r["season"]) for r in season_counts if int(r["n_teams"]) >= 20]
            rank_season = big[0] if big else int(season_counts[0]["season"])

        team_games: dict[str, int] = {}
        opp_abbr_to_id: dict[str, str] = {}
        # rank_tables[(col, pos_or_none)][opp_team_id] = (rank, rank_of, avg_allowed)
        rank_tables: dict[tuple[str, Optional[str]], dict[str, tuple[int, int, float]]] = {}
        needed_cols = {
            c for pr in prop_rows if (c := _prop_stat_col(sport, pr["stat_type"])) is not None
        }

        if rank_season is not None and needed_cols:
            tg_rows = db.execute(
                text(
                    """
                    SELECT opponent_team_id, MAX(opponent_abbr) AS opp_abbr, COUNT(DISTINCT game_id) AS games
                    FROM player_game_stats
                    WHERE sport = :sport
                      AND season = :season
                      AND coalesce(did_not_play, false) = false
                      AND coalesce(season_type, 2) IN (2, 3)
                      AND opponent_team_id IS NOT NULL
                    GROUP BY opponent_team_id
                    """
                ),
                {"sport": sport, "season": rank_season},
            ).mappings().all()
            for r in tg_rows:
                g_cnt = int(r["games"])
                if g_cnt > 0:
                    oid = str(r["opponent_team_id"])
                    team_games[oid] = g_cnt
                    oa = _norm_team(sport, r["opp_abbr"])
                    if oa:
                        opp_abbr_to_id[oa] = oid

            if team_games:
                n_teams = len(team_games)
                cols_sorted = sorted(needed_cols)
                sum_exprs = ", ".join(f"SUM(COALESCE(s.{c}, 0)) AS {c}" for c in cols_sorted)
                agg_rows = db.execute(
                    text(
                        f"""
                        SELECT s.opponent_team_id, p.position_abbr AS pos, {sum_exprs}
                        FROM player_game_stats s
                        JOIN players p ON p.id = s.player_id
                        WHERE s.sport = :sport
                          AND s.season = :season
                          AND coalesce(s.did_not_play, false) = false
                          AND coalesce(s.season_type, 2) IN (2, 3)
                          AND s.opponent_team_id IS NOT NULL
                        GROUP BY s.opponent_team_id, p.position_abbr
                        """
                    ),
                    {"sport": sport, "season": rank_season},
                ).mappings().all()

                def _build_rank_map(totals: dict[str, float]) -> dict[str, tuple[int, int, float]]:
                    avgs = {oid: totals[oid] / team_games[oid] for oid in team_games}
                    ordered = sorted(team_games.keys(), key=lambda oid: (avgs[oid], oid))
                    return {
                        oid: (idx + 1, n_teams, round(avgs[oid], 1))
                        for idx, oid in enumerate(ordered)
                    }

                min_pos_teams = max(2, n_teams // 3)
                for col in cols_sorted:
                    overall_totals: dict[str, float] = {oid: 0.0 for oid in team_games}
                    by_pos_totals: dict[str, dict[str, float]] = {}
                    for ar in agg_rows:
                        oid = str(ar["opponent_team_id"])
                        if oid not in team_games:
                            continue
                        val = float(ar[col] or 0.0)
                        overall_totals[oid] += val
                        pos = (ar["pos"] or "").strip().upper()
                        if pos:
                            pos_map = by_pos_totals.setdefault(pos, {k_id: 0.0 for k_id in team_games})
                            pos_map[oid] += val

                    rank_tables[(col, None)] = _build_rank_map(overall_totals)
                    for pos, totals in by_pos_totals.items():
                        nonzero = sum(1 for v in totals.values() if v > 0)
                        if nonzero >= min_pos_teams:
                            rank_tables[(col, pos)] = _build_rank_map(totals)

        for pr in prop_rows:
            col = _prop_stat_col(sport, pr["stat_type"])
            if not col:
                continue
            pname = pr["player_name"]
            plogs = log_by_name.get(pname, [])
            pmeta = player_meta.get(pname, {})
            k = f"{pr['game_id']}|{pname}|{pr['stat_type']}"

            # L5 & season hit-rates
            if plogs:
                latest_season = plogs[0]["season"]
                vals = [float(x[col]) for x in plogs if x.get(col) is not None and x["season"] == latest_season]
                if len(vals) >= 2:
                    line = float(pr["line"])
                    l5_vals = vals[:5]
                    entry = insights.setdefault(k, {})
                    entry["l5_hits"] = [1 if v > line else 0 for v in l5_vals]
                    entry["l5_count"] = len(l5_vals)
                    entry["season_hits"] = sum(1 for v in vals if v > line)
                    entry["season_games"] = len(vals)

            # Resolve opponent team from game + player team
            home_id = str(pr["home_team_id"]) if pr["home_team_id"] is not None else ""
            away_id = str(pr["away_team_id"]) if pr["away_team_id"] is not None else ""
            home_abbr = _norm_team(sport, pr["home_team_abbr"])
            away_abbr = _norm_team(sport, pr["away_team_abbr"])

            opp_id = ""
            opp_abbr = ""
            if home_abbr or away_abbr or home_id or away_id:
                p_team_abbr = _norm_team(sport, pr["team"]) or _norm_team(sport, pmeta.get("current_team_abbr"))
                p_team_id = str(pmeta.get("current_team_id") or "")
                if not p_team_abbr and not p_team_id and plogs:
                    p_team_abbr = _norm_team(sport, plogs[0].get("team_abbr"))
                    p_team_id = str(plogs[0].get("team_id") or "")

                if (p_team_id and p_team_id == home_id) or (p_team_abbr and p_team_abbr == home_abbr):
                    opp_id, opp_abbr = away_id, away_abbr
                elif (p_team_id and p_team_id == away_id) or (p_team_abbr and p_team_abbr == away_abbr):
                    opp_id, opp_abbr = home_id, home_abbr

            if not opp_id and opp_abbr and opp_abbr in opp_abbr_to_id:
                opp_id = opp_abbr_to_id[opp_abbr]

            if opp_abbr or opp_id:
                pos = (pmeta.get("position_abbr") or "").strip().upper() or None
                table = rank_tables.get((col, pos)) or rank_tables.get((col, None))
                used_pos = pos if (col, pos) in rank_tables else None
                if table and opp_id in table:
                    rk, rk_of, avg_alw = table[opp_id]
                    entry = insights.setdefault(k, {})
                    entry["opp_abbr"] = opp_abbr or None
                    entry["opp_rank"] = rk
                    entry["opp_rank_of"] = rk_of
                    entry["opp_avg_allowed"] = avg_alw
                    entry["opp_pos"] = used_pos

                if plogs:
                    h2h_vals = [
                        float(x[col])
                        for x in plogs
                        if x.get(col) is not None
                        and (
                            (opp_id and str(x.get("opponent_team_id") or "") == opp_id)
                            or (opp_abbr and _norm_team(sport, x.get("opponent_abbr")) == opp_abbr)
                        )
                    ]
                    if h2h_vals:
                        entry = insights.setdefault(k, {})
                        entry["h2h_games"] = len(h2h_vals)
                        entry["h2h_avg"] = round(sum(h2h_vals) / len(h2h_vals), 1)
                        if opp_abbr and "opp_abbr" not in entry:
                            entry["opp_abbr"] = opp_abbr

    return {"insights": insights}


@router.get("/models/lab")
def get_public_model_lab(
    response: Response,
    sport: Literal["nfl", "nba"] = Query("nfl"),
    db: Session = Depends(get_db),
):
    """Public read-only Model Lab summary: human names, walk-forward baselines, calibration bins.

    Exposes aggregates only — never feature values, fit weights, or restricted-source rows.
    """
    response.headers["Cache-Control"] = CACHE_MED

    # Pick the newest finished backtest run for this sport (preferring the active published model_key)
    # so NFL and NBA runs are never mixed together in metrics or calibration bins.
    run_row = db.execute(
        text(
            """
            SELECT lr.id
            FROM lab_runs lr
            WHERE lr.kind = 'backtest'
              AND lr.status = 'done'
              AND (lr.model_key LIKE :prefix OR lr.spec_json->>'sport' = :sport)
              AND EXISTS (
                SELECT 1 FROM backtest_predictions bp
                WHERE bp.run_id = lr.id AND bp.p_home IS NOT NULL AND bp.y_home_win IS NOT NULL
              )
            ORDER BY
              EXISTS (
                SELECT 1
                FROM model_versions mv
                JOIN model_publications mp ON mp.model_version_id = mv.id AND mp.retired_at IS NULL
                WHERE mv.model_key = lr.model_key AND mv.sport = :sport
              ) DESC,
              lr.id DESC
            LIMIT 1
            """
        ),
        {"sport": sport, "prefix": f"{sport}_%"},
    ).mappings().first()

    brows = (
        db.execute(
            text(
                """
                SELECT p_home, y_home_win, p_market, p_elo, p_const, season
                FROM backtest_predictions
                WHERE run_id = :rid AND p_home IS NOT NULL AND y_home_win IS NOT NULL
                """
            ),
            {"rid": run_row["id"]},
        ).fetchall()
        if run_row
        else []
    )

    def _metrics(col_idx: int) -> Optional[dict]:
        pairs = [(float(r[col_idx]), int(r[1])) for r in brows if r[col_idx] is not None]
        if not pairs:
            return None
        brier = sum((p - y) ** 2 for p, y in pairs) / len(pairs)
        ll = -sum(
            y * math.log(max(min(p, 0.999), 0.001)) + (1 - y) * math.log(max(min(1 - p, 0.999), 0.001))
            for p, y in pairs
        ) / len(pairs)
        acc = sum(1 for p, y in pairs if (p >= 0.5) == (y == 1)) / len(pairs)
        return {"n": len(pairs), "brier": round(brier, 4), "logloss": round(ll, 4), "accuracy": round(acc, 4)}

    bins = []
    seasons = sorted({int(r[5]) for r in brows if r[5] is not None})
    if brows:
        for i in range(10):
            lo, hi = i / 10.0, (i + 1) / 10.0
            sub = [(float(r[0]), int(r[1])) for r in brows if lo <= float(r[0]) < (hi if i < 9 else 1.01)]
            bins.append(
                {
                    "lo": lo,
                    "hi": hi,
                    "n": len(sub),
                    "mean_p": round(sum(p for p, _ in sub) / len(sub), 4) if sub else None,
                    "frac_pos": round(sum(y for _, y in sub) / len(sub), 4) if sub else None,
                }
            )

    # Published models (human-friendly names + summaries only)
    ver_rows = db.execute(
        text(
            """
            SELECT mv.id, mv.model_key, mv.sport, mv.target, mv.version,
                   mp.mode
            FROM model_versions mv
            LEFT JOIN model_publications mp
              ON mp.model_version_id = mv.id AND mp.retired_at IS NULL
            WHERE mv.sport = :sport
            ORDER BY (mp.mode IS NOT NULL) DESC, mv.id DESC
            LIMIT 8
            """
        ),
        {"sport": sport},
    ).mappings().all()

    models_out = []
    seen_keys: set[str] = set()
    for mv in ver_rows:
        mk = str(mv["model_key"])
        if mk in seen_keys:
            continue
        seen_keys.add(mk)
        name, summary = _friendly_model(mk, mv["sport"], mv["target"])
        g_row = db.execute(
            text(
                """
                SELECT count(*) AS n, avg(lpg.brier) AS avg_brier
                FROM live_predictions lp
                JOIN live_prediction_grades lpg ON lpg.prediction_id = lp.id
                WHERE lp.model_version_id = :vid
                """
            ),
            {"vid": mv["id"]},
        ).mappings().first()
        n_graded = int(g_row["n"] or 0) if g_row else 0
        avg_brier = round(float(g_row["avg_brier"]), 4) if g_row and g_row["avg_brier"] is not None else None
        status = "live" if mv["mode"] == "live" else ("provisional" if mv["mode"] == "provisional" else "benchmarked")
        models_out.append(
            {
                "id": int(mv["id"]),
                "name": name,
                "summary": summary,
                "target": _TARGET_LABELS.get(str(mv["target"]), str(mv["target"])),
                "version": int(mv["version"]),
                "status": status,
                "n_graded": n_graded,
                "avg_brier": avg_brier,
            }
        )

    live_tot = db.execute(
        text(
            """
            SELECT count(*) AS n, avg(lpg.brier) AS avg_brier
            FROM live_prediction_grades lpg
            JOIN live_predictions lp ON lp.id = lpg.prediction_id
            JOIN model_versions mv ON mv.id = lp.model_version_id
            WHERE mv.sport = :sport
            """
        ),
        {"sport": sport},
    ).mappings().first()

    return {
        "sport": sport,
        "seasons": [seasons[0], seasons[-1]] if seasons else [],
        "n_total": len(brows),
        "model": _metrics(0),
        "market": _metrics(2),
        "elo": _metrics(3),
        "always_home": _metrics(4),
        "bins": bins,
        "models": models_out,
        "live": {
            "n_graded": int(live_tot["n"] or 0) if live_tot else 0,
            "avg_brier": round(float(live_tot["avg_brier"]), 4)
            if live_tot and live_tot["avg_brier"] is not None
            else None,
            "clv_status": "Pending T-60 close snapshots",
        },
    }
