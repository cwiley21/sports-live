"""Pure Sportradar NBA v8 payload parsers.

No database, network or configuration access: each function takes an already-decoded dict
and returns plain dicts. Required identifiers fail loudly with ParseError; unknown keys are
ignored; null statistics are dropped (never coerced to 0) while a real zero is kept.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from src.ingest.parse_util import parse_birth_date, to_float


class ParseError(ValueError):
    """A required key was missing or malformed in a payload."""


def _require(obj: Any, key: str, where: str) -> Any:
    if not isinstance(obj, dict) or obj.get(key) in (None, ""):
        raise ParseError(f"missing required key '{key}' at {where}")
    return obj[key]


def _list(obj: Any, key: str) -> list:
    val = obj.get(key) if isinstance(obj, dict) else None
    return val if isinstance(val, list) else []


def _stats(obj: Any) -> dict:
    """Numeric values only, as floats; None / non-numeric values are dropped."""
    out: dict = {}
    if not isinstance(obj, dict):
        return out
    for k, v in obj.items():
        if isinstance(v, bool) or isinstance(v, (dict, list)):
            continue
        f = to_float(v)
        if f is not None:
            out[k] = f
    return out


def _utc_iso(value: Any) -> Optional[str]:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _team_ref(payload: dict, where: str) -> dict:
    return {
        "uuid": _require(payload, "id", where),
        "alias": _require(payload, "alias", where),
        "reference": str(_require(payload, "reference", where)),
    }


def parse_hierarchy(payload: dict) -> list[dict]:
    teams: list[dict] = []
    for ci, conf in enumerate(_list(payload, "conferences")):
        for di, div in enumerate(_list(conf, "divisions")):
            for ti, team in enumerate(_list(div, "teams")):
                where = f"conferences[{ci}].divisions[{di}].teams[{ti}]"
                ref = _team_ref(team, where)
                teams.append({
                    **ref,
                    "sr_id": team.get("sr_id"),
                    "name": team.get("name"),
                    "market": team.get("market"),
                })
    return teams


def parse_team_profile(payload: dict) -> dict:
    team = _team_ref(payload, "team profile")
    players = []
    for i, p in enumerate(_list(payload, "players")):
        where = f"players[{i}]"
        raw_dob = p.get("birth_date") or p.get("birthdate")
        dob = parse_birth_date(raw_dob)
        players.append({
            "uuid": _require(p, "id", where),
            "sr_id": p.get("sr_id"),
            "reference": p.get("reference"),
            "full_name": p.get("full_name"),
            "first_name": p.get("first_name"),
            "last_name": p.get("last_name"),
            "position": p.get("position"),
            "primary_position": p.get("primary_position"),
            "birth_date": dob.isoformat() if dob else None,
            "jersey_number": p.get("jersey_number"),
            "status": p.get("status"),
        })
    return {"team": team, "players": players}


def _total_avg(obj: Any) -> dict:
    obj = obj if isinstance(obj, dict) else {}
    return {"total": _stats(obj.get("total")), "average": _stats(obj.get("average"))}


def parse_team_statistics(payload: dict) -> dict:
    # The live NBA v8 seasonal statistics payload carries the team id but not alias/reference at the
    # top level (job 90 failed on this). Only the id is needed downstream, so the rest is optional.
    ref = payload.get("reference")
    team = {
        "uuid": _require(payload, "id", "team statistics"),
        "alias": payload.get("alias"),
        "reference": str(ref) if ref is not None else None,
    }
    players = []
    for i, p in enumerate(_list(payload, "players")):
        where = f"players[{i}]"
        players.append({
            "uuid": _require(p, "id", where),
            "reference": p.get("reference"),
            "full_name": p.get("full_name"),
            **_total_avg(p),
        })
    return {
        "team": team,
        "own": _total_avg(payload.get("own_record")),
        "opponents": _total_avg(payload.get("opponents")),
        "players": players,
    }


def parse_schedule(payload: dict) -> list[dict]:
    games = []
    for i, g in enumerate(_list(payload, "games")):
        where = f"games[{i}]"
        home = g.get("home") or {}
        away = g.get("away") or {}
        games.append({
            "uuid": _require(g, "id", where),
            "reference": g.get("reference"),
            "status": g.get("status"),
            "coverage": g.get("coverage"),
            "scheduled": _utc_iso(g.get("scheduled")),
            "home_alias": _require(home, "alias", f"{where}.home"),
            "away_alias": _require(away, "alias", f"{where}.away"),
            "home_reference": home.get("reference"),
            "away_reference": away.get("reference"),
        })
    return games


def _summary_side(side: Any, where: str) -> dict:
    side = side if isinstance(side, dict) else {}
    return {
        "alias": _require(side, "alias", where),
        "reference": side.get("reference"),
        "stats": _stats(side.get("statistics")),
        "players": [
            {
                "uuid": _require(p, "id", f"{where}.players[{i}]"),
                "reference": p.get("reference"),
                "full_name": p.get("full_name"),
                "stats": _stats(p.get("statistics")),
            }
            for i, p in enumerate(_list(side, "players"))
        ],
    }


def parse_summary(payload: dict) -> dict:
    return {
        "game": {
            "uuid": _require(payload, "id", "game summary"),
            "reference": payload.get("reference"),
            "status": payload.get("status"),
            "scheduled": _utc_iso(payload.get("scheduled")),
        },
        "home": _summary_side(payload.get("home"), "home"),
        "away": _summary_side(payload.get("away"), "away"),
    }


def parse_pbp(payload: dict) -> list[dict]:
    shots = []
    for period in _list(payload, "periods"):
        for ev in _list(period, "events"):
            fg = next(
                (s for s in _list(ev, "statistics") if isinstance(s, dict) and s.get("type") == "fieldgoal"),
                None,
            )
            if fg is None:
                continue
            loc = ev.get("location") if isinstance(ev.get("location"), dict) else {}
            shots.append({
                "event_id": _require(ev, "id", "pbp event"),
                "event_type": ev.get("event_type"),
                "coord_x": to_float(loc.get("coord_x")),
                "coord_y": to_float(loc.get("coord_y")),
                "action_area": loc.get("action_area"),
                "shot_type": fg.get("shot_type"),
                "shot_distance": to_float(fg.get("shot_distance")),
                "three_point_shot": fg.get("three_point_shot"),
                "made": fg.get("made"),
                "points": fg.get("points"),
            })
    return shots
