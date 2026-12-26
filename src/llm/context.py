"""Strictly DB-only grounded context builders and anti-hallucination prompts for the Embedded Analyst."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from src.data.db_substitutes import nfl_team_form
from src.lab.nba.outlook import build_nba_outlook
from src.lab.outlook import build_lab_outlook
from src.models import (
    Game,
    GameOdds,
    GameOddsHistory,
    NflverseGame,
    Player,
    PlayerGameStat,
    PlayerProp,
    PlayerPropHistory,
    PlayerStatus,
    PlayerStatusSnapshot,
    TeamGameStat,
    WeatherForecast,
)
from src.nba_analytics.teams import TEAM_INFO as NBA_TEAM_INFO
from src.nflverse.teams import NFL_TEAM_ESPN_ID, TEAM_INFO as NFL_TEAM_INFO, canonical_abbr

logger = logging.getLogger("nfl_live.llm.context")

GAME_ANALYST_SYSTEM_PROMPT = """\
You are a disciplined quantitative sports analyst inside a prediction app.
Analyze ONLY the JSON context provided by the user.

Strict grounding rules:
- Cite ONLY numbers, odds, lines, projections, hit rates, weather, and injuries present in the context JSON.
- Never invent or extrapolate stats, injuries, lines, or records not present in the JSON.
- If a category is null, empty, or listed in data_status.missing_fields, refer to it explicitly as "unavailable".
- Be crisp, direct, and concise. Return valid JSON matching the requested schema only.
"""

PROP_ANALYST_SYSTEM_PROMPT = """\
You are a disciplined player-prop analyst inside a prediction app.
Evaluate ONLY the stored player props and historical hit-rate stats in the JSON context provided.

Strict grounding rules:
- Every pick MUST reference an exact prop_id, player_name, stat_type, and line from the "props" array.
- Do NOT invent new prop_ids, stat_types, lines, or hit rates.
- If hit_rate or history or player_status is null, state that it is "unavailable".
- Choose direction "OVER", "UNDER", or "PASS" (use "PASS" when data is thin or edge is unclear).
- Return valid JSON matching the requested schema only.
"""

ASK_ANALYST_SYSTEM_PROMPT = """\
You are a concise, grounded sports betting analyst answering a single user question about one game.
Answer ONLY from the JSON context provided.

Strict grounding rules:
- Cite ONLY numbers, teams, players, prop_ids, odds, and Model Lab figures present in the JSON context.
- If the question asks about data that is null or listed in data_status.missing_fields, clearly state it is unavailable.
- Include only verified prop_id integers from the context in cited_prop_ids (or [] if none).
- Keep the answer under 90 words, crisp and direct. Return valid JSON matching the requested schema only.
"""


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _parse_dt(value: Optional[Any]) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _implied_prob_pct(ml: Optional[int]) -> Optional[float]:
    if ml is None or ml == 0:
        return None
    if ml < 0:
        return round(100.0 * abs(ml) / (abs(ml) + 100.0), 1)
    return round(100.0 * 100.0 / (ml + 100.0), 1)


def compute_context_hash(payload: dict[str, Any]) -> str:
    """Deterministic SHA-256 hash over grounded DB context."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _prop_stat_col(sport: str, stat_type: str) -> Optional[str]:
    if sport == "nfl":
        return {
            "player_pass_yds": "pass_yds",
            "player_pass_tds": "pass_td",
            "player_rush_yds": "rush_yds",
            "player_rush_tds": "rush_td",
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
        }.get(stat_type)
    if sport == "mlb":
        return {
            "batter_hits": "bat_h",
            "pitcher_strikeouts": "pit_k",
        }.get(stat_type)
    return None


def _nfl_team_meta(abbr: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    if not abbr:
        return None, None, None
    norm = canonical_abbr(abbr)
    espn_id = NFL_TEAM_ESPN_ID.get(norm)
    info = NFL_TEAM_INFO.get(str(espn_id)) if espn_id else None
    return norm, (info["name"] if info else norm), (str(espn_id) if espn_id else None)


def _nba_team_meta(team_id: Optional[str], abbr: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if team_id and str(team_id) in NBA_TEAM_INFO:
        info = NBA_TEAM_INFO[str(team_id)]
        return info.abbr, info.name
    return abbr, abbr


def _db_game_form(db: Session, sport: str, team_id: Optional[str], team_abbr: Optional[str], limit: int = 5) -> Optional[dict]:
    if not team_id and not team_abbr:
        return None
    filters = [
        Game.sport == sport,
        Game.completed.is_(True),
        Game.home_score.is_not(None),
        Game.away_score.is_not(None),
    ]
    if team_id:
        tid = str(team_id)
        filters.append(or_(Game.home_team_id == tid, Game.away_team_id == tid))
        is_home_fn = lambda g: str(g.home_team_id) == tid  # noqa: E731
    else:
        filters.append(or_(Game.home_team_abbr == team_abbr, Game.away_team_abbr == team_abbr))
        is_home_fn = lambda g: g.home_team_abbr == team_abbr  # noqa: E731

    rows = (
        db.execute(select(Game).where(*filters).order_by(Game.game_date.desc()).limit(limit))
        .scalars()
        .all()
    )
    if not rows:
        return None
    games = []
    for g in rows:
        is_home = is_home_fn(g)
        pf = int(g.home_score if is_home else g.away_score)
        pa = int(g.away_score if is_home else g.home_score)
        games.append({"won": pf > pa, "pf": pf, "pa": pa})
    wins = sum(1 for g in games if g["won"])
    losses = len(games) - wins
    avg_for = sum(g["pf"] for g in games) / len(games)
    avg_against = sum(g["pa"] for g in games) / len(games)
    streak_char = "W" if games[0]["won"] else "L"
    streak_n = 0
    for g in games:
        if g["won"] == games[0]["won"]:
            streak_n += 1
        else:
            break
    return {
        "last5": f"{wins}-{losses}",
        "avg_pts_for": round(avg_for, 1),
        "avg_pts_against": round(avg_against, 1),
        "differential": round(avg_for - avg_against, 1),
        "streak": f"{streak_char}{streak_n}",
    }


def _db_game_h2h(db: Session, sport: str, home_id: Optional[str], away_id: Optional[str], exclude_espn_id: str) -> list[dict]:
    if not home_id or not away_id:
        return []
    rows = (
        db.execute(
            select(Game)
            .where(
                Game.sport == sport,
                Game.completed.is_(True),
                Game.home_score.is_not(None),
                Game.away_score.is_not(None),
                Game.espn_id != exclude_espn_id,
                or_(
                    and_(Game.home_team_id == str(home_id), Game.away_team_id == str(away_id)),
                    and_(Game.home_team_id == str(away_id), Game.away_team_id == str(home_id)),
                ),
            )
            .order_by(Game.game_date.desc())
            .limit(5)
        )
        .scalars()
        .all()
    )
    return [
        {
            "date": g.game_date.date().isoformat() if g.game_date else None,
            "away": g.away_team_abbr,
            "home": g.home_team_abbr,
            "away_score": g.away_score,
            "home_score": g.home_score,
        }
        for g in rows
    ]


def _injuries_from_db(
    db: Session, sport: str, game_id: str, team_abbrs: list[str], limit: int = 10
) -> tuple[list[dict], Optional[datetime]]:
    teams = [t for t in team_abbrs if t]
    if not teams and not game_id:
        return [], None

    conds = [PlayerStatusSnapshot.game_id == str(game_id)]
    if teams:
        conds.append(PlayerStatusSnapshot.team_abbr.in_(teams))

    snap_rows = db.execute(
        select(
            Player.name,
            PlayerStatusSnapshot.position_abbr,
            PlayerStatusSnapshot.team_abbr,
            PlayerStatusSnapshot.injury_status,
            PlayerStatusSnapshot.injury_detail,
            PlayerStatusSnapshot.snapshot_at,
        )
        .join(Player, Player.id == PlayerStatusSnapshot.player_id)
        .where(
            Player.sport == sport,
            or_(*conds),
            PlayerStatusSnapshot.injury_status.is_not(None),
        )
        .order_by(PlayerStatusSnapshot.snapshot_at.desc())
        .limit(80)
    ).all()

    injuries: list[dict] = []
    seen: set[tuple[str, str]] = set()
    latest_ts: Optional[datetime] = None
    for name, pos, team, status, detail, snap_at in snap_rows:
        if str(status).strip().lower() == "active":
            continue
        key = (str(name or ""), str(team or ""))
        if key in seen:
            continue
        seen.add(key)
        ts = _parse_dt(snap_at)
        if ts and (latest_ts is None or ts > latest_ts):
            latest_ts = ts
        injuries.append(
            {
                "name": name,
                "team": team,
                "pos": pos,
                "status": status,
                "detail": None if detail in (None, "", "Not Specified") else detail,
            }
        )
        if len(injuries) >= limit:
            break

    if not injuries and teams:
        cur_rows = db.execute(
            select(
                Player.name,
                Player.position_abbr,
                Player.current_team_abbr,
                PlayerStatus.injury_status,
                PlayerStatus.injury_detail,
                PlayerStatus.updated_at,
            )
            .join(PlayerStatus, PlayerStatus.player_id == Player.id)
            .where(
                Player.sport == sport,
                Player.current_team_abbr.in_(teams),
                PlayerStatus.injury_status.is_not(None),
            )
            .order_by(PlayerStatus.updated_at.desc())
            .limit(40)
        ).all()
        for name, pos, team, status, detail, updated_at in cur_rows:
            if str(status).strip().lower() == "active":
                continue
            ts = _parse_dt(updated_at)
            if ts and (latest_ts is None or ts > latest_ts):
                latest_ts = ts
            injuries.append(
                {
                    "name": name,
                    "team": team,
                    "pos": pos,
                    "status": status,
                    "detail": None if detail in (None, "", "Not Specified") else detail,
                }
            )
            if len(injuries) >= limit:
                break

    return injuries, latest_ts


def _compact_nfl_lab(outlook: Optional[dict]) -> Optional[dict]:
    if not outlook:
        return None
    proj = outlook.get("projection")
    mkt = outlook.get("market")
    drivers = outlook.get("drivers") or []
    if not proj and not mkt:
        return None
    return {
        "projection": {
            "p_home": proj.get("p_home"),
            "margin_home": proj.get("margin_home"),
            "margin_lo": proj.get("margin_lo"),
            "margin_hi": proj.get("margin_hi"),
            "total_pts": proj.get("total_pts"),
            "total_lo": proj.get("total_lo"),
            "total_hi": proj.get("total_hi"),
        }
        if proj
        else None,
        "market": {
            "p_home_no_vig": mkt.get("p_home_no_vig"),
            "edge_pp": mkt.get("edge_pp"),
            "total_line": mkt.get("total_line"),
            "source": mkt.get("source"),
        }
        if mkt
        else None,
        "top_drivers": [d.get("text") for d in drivers[:3] if isinstance(d, dict) and d.get("text")],
    }


def _compact_nba_lab(outlook: Optional[dict]) -> Optional[dict]:
    if not outlook:
        return None
    proj = outlook.get("projection")
    mkt = outlook.get("market")
    adj = outlook.get("adjusted")
    if not proj and not mkt and not adj:
        return None
    return {
        "projection": {
            "margin_home": round(proj["margin_home"], 1) if proj.get("margin_home") is not None else None,
            "total": round(proj["total"], 1) if proj.get("total") is not None else None,
            "home_pts": round(proj["home_pts"], 1) if proj.get("home_pts") is not None else None,
            "away_pts": round(proj["away_pts"], 1) if proj.get("away_pts") is not None else None,
            "possessions": round(proj["possessions"], 1) if proj.get("possessions") is not None else None,
        }
        if proj
        else None,
        "market": {
            "p_home_no_vig": mkt.get("p_home_no_vig"),
            "total_line": mkt.get("total_line"),
            "source": mkt.get("source"),
        }
        if mkt
        else None,
        "adjusted": {
            side: {
                "abbr": (adj.get(side) or {}).get("abbr"),
                "off_adj": round(adj[side]["off_rating_adj"], 1)
                if (adj.get(side) or {}).get("off_rating_adj") is not None
                else None,
                "def_adj": round(adj[side]["def_rating_adj"], 1)
                if (adj.get(side) or {}).get("def_rating_adj") is not None
                else None,
                "net_adj": round(adj[side]["net_rating_adj"], 1)
                if (adj.get(side) or {}).get("net_rating_adj") is not None
                else None,
                "pace": round(adj[side]["pace"], 1)
                if (adj.get(side) or {}).get("pace") is not None
                else None,
            }
            for side in ("away", "home")
        }
        if adj
        else None,
    }


def build_game_analyst_context(
    db: Session,
    sport: str,
    game_id: str,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Build strictly DB-only grounded context for game prediction & Q&A."""
    utc_now = now or datetime.now(timezone.utc)
    gid = str(game_id)
    timestamps: list[datetime] = []

    nv_game = None
    if sport == "nfl":
        nv_game = (
            db.execute(
                select(NflverseGame)
                .where(NflverseGame.espn == gid)
                .order_by(NflverseGame.season.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
    game_row = (
        db.execute(
            select(Game).where(Game.espn_id == gid, Game.sport == sport).limit(1)
        )
        .scalars()
        .first()
    )

    home_abbr: Optional[str] = None
    away_abbr: Optional[str] = None
    home_name: Optional[str] = None
    away_name: Optional[str] = None
    home_id: Optional[str] = game_row.home_team_id if game_row else None
    away_id: Optional[str] = game_row.away_team_id if game_row else None
    start_time: Optional[str] = None
    status_state: Optional[str] = game_row.state if game_row else None

    if nv_game is not None:
        home_abbr, home_name, nv_home_id = _nfl_team_meta(nv_game.home_team)
        away_abbr, away_name, nv_away_id = _nfl_team_meta(nv_game.away_team)
        home_id = home_id or nv_home_id
        away_id = away_id or nv_away_id
        start_time = _iso(nv_game.kickoff_utc) or (nv_game.gameday.date().isoformat() if nv_game.gameday else None)
        if nv_game.home_score is not None and nv_game.away_score is not None:
            status_state = "post"
        elif status_state is None:
            status_state = "pre"
    elif game_row is not None:
        if sport == "nba":
            home_abbr, home_name = _nba_team_meta(game_row.home_team_id, game_row.home_team_abbr)
            away_abbr, away_name = _nba_team_meta(game_row.away_team_id, game_row.away_team_abbr)
        else:
            home_abbr = game_row.home_team_abbr
            away_abbr = game_row.away_team_abbr
            home_name = home_abbr
            away_name = away_abbr
        start_time = _iso(game_row.game_date)
        if game_row.completed:
            status_state = "post"
        elif status_state is None:
            status_state = "pre"

    matchup = (
        {
            "home_abbr": home_abbr,
            "away_abbr": away_abbr,
            "home_name": home_name,
            "away_name": away_name,
            "start_time": start_time,
            "state": status_state,
            "season": nv_game.season if nv_game else (game_row.season if game_row else None),
            "week": nv_game.week if nv_game else (game_row.week if game_row else None),
        }
        if (home_abbr or away_abbr)
        else None
    )

    # Stored odds
    odds_row = (
        db.execute(select(GameOdds).where(GameOdds.game_id == gid, GameOdds.sport == sport))
        .scalars()
        .first()
    )
    odds_block = None
    if odds_row is not None:
        ts = _parse_dt(odds_row.fetched_at)
        if ts:
            timestamps.append(ts)
        odds_block = {
            "home_ml": odds_row.home_ml_odds,
            "away_ml": odds_row.away_ml_odds,
            "home_implied_pct": _implied_prob_pct(odds_row.home_ml_odds),
            "away_implied_pct": _implied_prob_pct(odds_row.away_ml_odds),
            "spread": odds_row.spread,
            "spread_odds": odds_row.spread_odds,
            "spread_away_odds": odds_row.spread_away_odds,
            "total": odds_row.total,
            "over_odds": odds_row.over_odds,
            "under_odds": odds_row.under_odds,
            "source": odds_row.source,
            "fetched_at": _iso(odds_row.fetched_at),
        }

    # Odds movement history
    hist_rows = (
        db.execute(
            select(GameOddsHistory)
            .where(GameOddsHistory.game_id == gid, GameOddsHistory.sport == sport)
            .order_by(GameOddsHistory.fetched_at.asc())
            .limit(40)
        )
        .scalars()
        .all()
    )
    line_movement = None
    if hist_rows:
        first, last = hist_rows[0], hist_rows[-1]
        first_imp = _implied_prob_pct(first.home_ml_odds)
        last_imp = _implied_prob_pct(last.home_ml_odds)
        line_movement = {
            "snapshots": len(hist_rows),
            "open_spread": first.spread,
            "curr_spread": last.spread,
            "spread_delta": round(float(last.spread) - float(first.spread), 1)
            if first.spread is not None and last.spread is not None
            else None,
            "open_total": first.total,
            "curr_total": last.total,
            "total_delta": round(float(last.total) - float(first.total), 1)
            if first.total is not None and last.total is not None
            else None,
            "open_home_ml": first.home_ml_odds,
            "curr_home_ml": last.home_ml_odds,
            "implied_delta_pp": round(last_imp - first_imp, 1)
            if first_imp is not None and last_imp is not None
            else None,
        }

    # Venue, rest, weather
    venue_weather = None
    if nv_game is not None:
        wx_row = (
            db.execute(
                select(WeatherForecast)
                .where(WeatherForecast.game_id == nv_game.game_id)
                .order_by(WeatherForecast.available_at.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )
        if wx_row is not None:
            ts = _parse_dt(wx_row.available_at)
            if ts:
                timestamps.append(ts)
        venue_weather = {
            "roof": nv_game.roof,
            "surface": nv_game.surface,
            "stadium_id": nv_game.stadium_id,
            "div_game": bool(nv_game.div_game) if nv_game.div_game is not None else False,
            "home_rest": nv_game.home_rest,
            "away_rest": nv_game.away_rest,
            "weather": {
                "lead_label": wx_row.lead_label,
                "temp_f": round(float(wx_row.temp_f), 1) if wx_row.temp_f is not None else None,
                "wind_mph": round(float(wx_row.wind_mph), 1) if wx_row.wind_mph is not None else None,
                "precip_prob": round(float(wx_row.precip_prob), 1) if wx_row.precip_prob is not None else None,
                "source": wx_row.source,
            }
            if wx_row
            else None,
        }
    elif game_row is not None and game_row.venue:
        venue_weather = {"venue": game_row.venue}

    # Model Lab outlook (strictly DB-only)
    model_lab = None
    try:
        if sport == "nfl" and home_abbr and away_abbr:
            outlook = build_lab_outlook(db, gid, {"away": away_abbr, "home": home_abbr}, now=utc_now)
            model_lab = _compact_nfl_lab(outlook)
        elif sport == "nba":
            outlook = build_nba_outlook(db, gid, utc_now)
            model_lab = _compact_nba_lab(outlook)
    except Exception as exc:
        logger.debug("Model Lab outlook unavailable for %s %s (%s)", sport, gid, type(exc).__name__)
        model_lab = None

    # Recent form & H2H
    home_form = None
    away_form = None
    h2h: list[dict[str, Any]] = []
    if sport == "nfl" and home_abbr and away_abbr:
        hf = nfl_team_form(db, home_abbr, 5)
        af = nfl_team_form(db, away_abbr, 5)
        if hf.get("last5") not in ("N/A", None):
            home_form = {k: hf[k] for k in ("last5", "avg_pts_for", "avg_pts_against", "differential", "streak")}
        if af.get("last5") not in ("N/A", None):
            away_form = {k: af[k] for k in ("last5", "avg_pts_for", "avg_pts_against", "differential", "streak")}
        if nv_game is not None:
            h2h_rows = (
                db.execute(
                    select(NflverseGame)
                    .where(
                        or_(
                            and_(NflverseGame.home_team == nv_game.home_team, NflverseGame.away_team == nv_game.away_team),
                            and_(NflverseGame.home_team == nv_game.away_team, NflverseGame.away_team == nv_game.home_team),
                        ),
                        NflverseGame.home_score.is_not(None),
                        NflverseGame.away_score.is_not(None),
                        NflverseGame.game_id != nv_game.game_id,
                    )
                    .order_by(NflverseGame.season.desc(), NflverseGame.week.desc())
                    .limit(5)
                )
                .scalars()
                .all()
            )
            h2h = [
                {
                    "season": r.season,
                    "week": r.week,
                    "away": r.away_team,
                    "home": r.home_team,
                    "away_score": r.away_score,
                    "home_score": r.home_score,
                }
                for r in h2h_rows
            ]
    else:
        home_form = _db_game_form(db, sport, home_id, home_abbr, 5)
        away_form = _db_game_form(db, sport, away_id, away_abbr, 5)
        h2h = _db_game_h2h(db, sport, home_id, away_id, gid)

    recent_form = {"home": home_form, "away": away_form} if (home_form or away_form) else None

    # Injuries
    team_abbrs = [t for t in (away_abbr, home_abbr) if t]
    injuries, inj_ts = _injuries_from_db(db, sport, gid, team_abbrs)
    if inj_ts:
        timestamps.append(inj_ts)

    missing_fields: list[str] = []
    if matchup is None:
        missing_fields.append("matchup")
    if odds_block is None:
        missing_fields.append("odds")
    if line_movement is None:
        missing_fields.append("line_movement")
    if sport == "nfl" and (not venue_weather or venue_weather.get("weather") is None):
        missing_fields.append("weather")
    if model_lab is None:
        missing_fields.append("model_lab")
    if recent_form is None:
        missing_fields.append("form")
    if not injuries:
        missing_fields.append("injuries")

    last_updated = _iso(max(timestamps)) if timestamps else None
    packet = {
        "sport": sport,
        "game_id": gid,
        "matchup": matchup,
        "odds": odds_block,
        "line_movement": line_movement,
        "venue_weather": venue_weather,
        "model_lab": model_lab,
        "recent_form": recent_form,
        "h2h": h2h,
        "injuries": injuries,
        "data_status": {
            "last_updated": last_updated,
            "missing_fields": missing_fields,
        },
    }
    return {
        **packet,
        "context_hash": compute_context_hash(packet),
    }


def build_prop_analyst_context(
    db: Session,
    sport: str,
    game_id: str,
    player_prop_id: Optional[int] = None,
    limit: int = 10,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    """Build strictly DB-only grounded context for player prop evaluation."""
    gid = str(game_id)
    game_ctx = build_game_analyst_context(db, sport, gid, now=now)

    prop_q = select(PlayerProp).where(PlayerProp.game_id == gid, PlayerProp.sport == sport)
    if player_prop_id is not None:
        prop_q = prop_q.where(PlayerProp.id == player_prop_id)
    else:
        prop_q = prop_q.where(PlayerProp.line > 0).order_by(PlayerProp.id.asc()).limit(limit)
    prop_rows = db.execute(prop_q).scalars().all()

    matchup = game_ctx.get("matchup") or {}
    home_abbr = matchup.get("home_abbr")
    away_abbr = matchup.get("away_abbr")

    # Opponent defense summary (from TeamGameStat, DB-only)
    opp_def_cache: dict[str, Optional[dict]] = {}

    def _opp_def(opp_abbr: Optional[str]) -> Optional[dict]:
        if not opp_abbr:
            return None
        if opp_abbr in opp_def_cache:
            return opp_def_cache[opp_abbr]
        t_rows = (
            db.execute(
                select(TeamGameStat)
                .where(TeamGameStat.sport == sport, TeamGameStat.team_abbr == opp_abbr)
                .order_by(TeamGameStat.season.desc(), TeamGameStat.game_date.desc())
                .limit(5)
            )
            .scalars()
            .all()
        )
        if not t_rows:
            opp_def_cache[opp_abbr] = None
            return None
        pts_a = [r.points_against for r in t_rows if r.points_against is not None]
        pass_a = [r.pass_yds for r in t_rows if r.pass_yds is not None]
        rush_a = [r.rush_yds for r in t_rows if r.rush_yds is not None]
        summary = {
            "team": opp_abbr,
            "games": len(t_rows),
            "avg_pts_allowed": round(sum(pts_a) / len(pts_a), 1) if pts_a else None,
            "avg_off_pass_yds": round(sum(pass_a) / len(pass_a), 1) if pass_a else None,
            "avg_off_rush_yds": round(sum(rush_a) / len(rush_a), 1) if rush_a else None,
        }
        opp_def_cache[opp_abbr] = summary
        return summary

    # Load history, player stats, and status for all candidate props
    names = list({p.player_name for p in prop_rows if p.player_name})
    logs_by_name: dict[str, list[PlayerGameStat]] = {}
    status_by_name: dict[str, dict[str, Any]] = {}
    if names:
        stat_rows = (
            db.execute(
                select(PlayerGameStat, Player.name)
                .join(Player, Player.id == PlayerGameStat.player_id)
                .where(
                    PlayerGameStat.sport == sport,
                    Player.name.in_(names),
                    or_(PlayerGameStat.did_not_play.is_(False), PlayerGameStat.did_not_play.is_(None)),
                )
                .order_by(PlayerGameStat.season.desc(), PlayerGameStat.game_date.desc())
                .limit(400)
            )
            .all()
        )
        for pgs, pname in stat_rows:
            logs_by_name.setdefault(str(pname), []).append(pgs)

        st_rows = (
            db.execute(
                select(Player.name, PlayerStatus.injury_status, PlayerStatus.injury_detail, PlayerStatus.roster_status)
                .join(PlayerStatus, PlayerStatus.player_id == Player.id)
                .where(Player.sport == sport, Player.name.in_(names))
            )
            .all()
        )
        for pname, inj_st, inj_det, rost_st in st_rows:
            status_by_name[str(pname)] = {
                "injury_status": inj_st,
                "injury_detail": None if inj_det in (None, "", "Not Specified") else inj_det,
                "roster_status": rost_st,
            }

    props_out: list[dict[str, Any]] = []
    valid_props: dict[int, dict[str, Any]] = {}

    for pr in prop_rows:
        hist = (
            db.execute(
                select(PlayerPropHistory)
                .where(
                    PlayerPropHistory.sport == sport,
                    PlayerPropHistory.game_id == gid,
                    PlayerPropHistory.player_name == pr.player_name,
                    PlayerPropHistory.stat_type == pr.stat_type,
                )
                .order_by(PlayerPropHistory.fetched_at.asc())
            )
            .scalars()
            .all()
        )
        history_block = None
        if len(hist) >= 2:
            op = float(hist[0].line)
            cu = float(hist[-1].line)
            history_block = {
                "open_line": op,
                "curr_line": cu,
                "line_delta": round(cu - op, 1),
                "snapshots": len(hist),
            }

        col = _prop_stat_col(sport, pr.stat_type)
        hit_rate = None
        if col:
            plogs = logs_by_name.get(pr.player_name, [])
            if plogs:
                latest_season = plogs[0].season
                vals = [
                    float(getattr(x, col))
                    for x in plogs
                    if x.season == latest_season and getattr(x, col, None) is not None
                ]
                if vals:
                    line = float(pr.line)
                    l5_vals = vals[:5]
                    hit_rate = {
                        "l5_values": [round(v, 1) for v in l5_vals],
                        "l5_avg": round(sum(l5_vals) / len(l5_vals), 1),
                        "l5_hits": sum(1 for v in l5_vals if v > line),
                        "l5_count": len(l5_vals),
                        "season_hits": sum(1 for v in vals if v > line),
                        "season_games": len(vals),
                        "season_avg": round(sum(vals) / len(vals), 1),
                    }

        opp_abbr = None
        if home_abbr and away_abbr and pr.team:
            if pr.team.upper() == home_abbr.upper():
                opp_abbr = away_abbr
            elif pr.team.upper() == away_abbr.upper():
                opp_abbr = home_abbr

        prop_entry = {
            "prop_id": int(pr.id),
            "player_name": pr.player_name,
            "team": pr.team,
            "stat_type": pr.stat_type,
            "line": float(pr.line),
            "price": pr.price,
            "source": pr.source,
            "history": history_block,
            "hit_rate": hit_rate,
            "player_status": status_by_name.get(pr.player_name),
            "opponent_summary": _opp_def(opp_abbr),
        }
        props_out.append(prop_entry)
        valid_props[int(pr.id)] = {
            "prop_id": int(pr.id),
            "player_name": pr.player_name,
            "stat_type": pr.stat_type,
            "line": float(pr.line),
            "team": pr.team,
        }

    packet = {
        "sport": sport,
        "game_id": gid,
        "matchup": game_ctx.get("matchup"),
        "odds": game_ctx.get("odds"),
        "venue_weather": game_ctx.get("venue_weather"),
        "model_lab": game_ctx.get("model_lab"),
        "injuries": game_ctx.get("injuries"),
        "props": props_out,
        "data_status": game_ctx.get("data_status"),
    }
    return {
        **packet,
        "valid_props": valid_props,
        "context_hash": compute_context_hash({"base": game_ctx["context_hash"], "props": props_out, "pid": player_prop_id}),
    }
