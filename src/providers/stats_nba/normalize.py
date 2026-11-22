"""stats.nba.com row normalizers: pure functions, no network, no database.

Each normalize_<kind> takes the dict {result set name: [row dict]} that
parse.result_sets_to_rows returns and gives back a list of plain dicts with "kind" first.
Conventions: ids are strings, counts are ints, minutes and rates are floats, flags are bools.
Percentages are fractions 0-1 as the API sends them, except the player TM_TOV_PCT, which the API
sends in percentage points and is converted here (plan 14-09 verified both against captures).

Why the guards: the feed is unofficial and untrusted. A null or oddly typed value becomes None
instead of a crash, but a row that cannot be keyed (no team or player id) raises ValueError, so
a changed payload fails the job loudly instead of writing a half-filled row. Error messages name
our own constants only, never row values.
"""
from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, Optional

_DIGITS = re.compile(r"[0-9]{1,12}")


def _s(value: Any) -> Optional[str]:
    """Text or None. A whole-number float (1000001.0) becomes "1000001", never "1000001.0"."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return str(int(value)) if value.is_integer() else str(value)
    text = str(value).strip()
    return text or None


def _id(value: Any) -> Optional[str]:
    """A digit-only id string, or None when the value is not one."""
    text = _s(value)
    return text if text is not None and _DIGITS.fullmatch(text) else None


def _need_id(value: Any, what: str) -> str:
    found = _id(value)
    if found is None:
        raise ValueError(f"stats.nba.com row has no valid {what}")
    return found


def _f(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _i(value: Any) -> Optional[int]:
    number = _f(value)
    if number is None or not number.is_integer():
        return None
    return int(number)


def _flag(value: Any) -> Optional[bool]:
    number = _i(value)
    return None if number is None else bool(number)


def _points_to_fraction(value: Any) -> Optional[float]:
    """A percentage sent in percentage POINTS (6.1 meaning 6.1%) as a 0-1 fraction (0.061).

    Captured 2025-26 payloads show leaguedashplayerstats sends TM_TOV_PCT this way while every
    other percentage column (team, lineup and the player's own TS, EFG, USG, AST) is a fraction.
    Rounded to 6 places so 14.1 becomes exactly 0.141, not 0.14100000000000001.
    """
    number = _f(value)
    return None if number is None else round(number / 100.0, 6)


def _birthdate(value: Any) -> Optional[date]:
    """commonplayerinfo BIRTHDATE ("1999-03-14T00:00:00") to a date; None when blank or odd."""
    text = _s(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def normalize_team_advanced(sets: dict) -> list[dict]:
    out = []
    for r in sets["LeagueDashTeamStats"]:
        out.append({
            "kind": "team_advanced",
            "nba_team_id": _need_id(r.get("TEAM_ID"), "team id"),
            "gp": _i(r.get("GP")),
            "min": _f(r.get("MIN")),
            "poss": _f(r.get("POSS")),
            "off_rating": _f(r.get("OFF_RATING")),
            "def_rating": _f(r.get("DEF_RATING")),
            "net_rating": _f(r.get("NET_RATING")),
            "pace": _f(r.get("PACE")),
            "efg_pct": _f(r.get("EFG_PCT")),
            "ts_pct": _f(r.get("TS_PCT")),
            "tov_pct": _f(r.get("TM_TOV_PCT")),
        })
    return out


def normalize_team_four_factors(sets: dict) -> list[dict]:
    out = []
    for r in sets["LeagueDashTeamStats"]:
        out.append({
            "kind": "team_four_factors",
            "nba_team_id": _need_id(r.get("TEAM_ID"), "team id"),
            "opp_efg_pct": _f(r.get("OPP_EFG_PCT")),
            "opp_tov_pct": _f(r.get("OPP_TOV_PCT")),
        })
    return out


def normalize_player_advanced(sets: dict) -> list[dict]:
    out = []
    for r in sets["LeagueDashPlayerStats"]:
        out.append({
            "kind": "player_advanced",
            "nba_player_id": _need_id(r.get("PLAYER_ID"), "player id"),
            "name": _s(r.get("PLAYER_NAME")),
            "nba_team_id": _id(r.get("TEAM_ID")),
            "gp": _i(r.get("GP")),
            "min": _f(r.get("MIN")),
            "ts_pct": _f(r.get("TS_PCT")),
            "efg_pct": _f(r.get("EFG_PCT")),
            "usg_pct": _f(r.get("USG_PCT")),
            "ast_pct": _f(r.get("AST_PCT")),
            # Player TM_TOV_PCT arrives in percentage points (confirmed in plan 14-09 capture).
            "tov_pct": _points_to_fraction(r.get("TM_TOV_PCT")),
        })
    return out


def _group_players(group_id: Any) -> list[str]:
    """GROUP_ID "-1000001-1000004-...-" to ["1000001", "1000004", ...]; non-id parts dropped."""
    text = _s(group_id) or ""
    return [part for part in text.split("-") if _DIGITS.fullmatch(part)]


def normalize_lineups(sets: dict) -> list[dict]:
    out = []
    for r in sets["Lineups"]:
        group_id = _s(r.get("GROUP_ID"))
        if group_id is None:
            raise ValueError("stats.nba.com row has no valid group id")
        out.append({
            "kind": "lineup",
            "nba_team_id": _need_id(r.get("TEAM_ID"), "team id"),
            "group_id": group_id,
            "group_name": _s(r.get("GROUP_NAME")),
            "player_ids": _group_players(group_id),
            "gp": _i(r.get("GP")),
            "min": _f(r.get("MIN")),
            "off_rating": _f(r.get("OFF_RATING")),
            "def_rating": _f(r.get("DEF_RATING")),
            "net_rating": _f(r.get("NET_RATING")),
        })
    return out


def normalize_onoff(sets: dict, team_id: Optional[str] = None) -> list[dict]:
    """One row per player, joining the on-court and off-court sets on VS_PLAYER_ID.

    team_id is the team the call asked for; it is used only when a row carries no TEAM_ID.
    A player present in one set only gets None for the other side's fields.
    """
    merged: dict[str, dict] = {}
    for set_name, side in (("PlayersOnCourtTeamPlayerOnOffDetails", "on"),
                           ("PlayersOffCourtTeamPlayerOnOffDetails", "off")):
        for r in sets[set_name]:
            player = _need_id(r.get("VS_PLAYER_ID"), "player id")
            row = merged.setdefault(player, {
                "kind": "onoff",
                "nba_team_id": _id(r.get("TEAM_ID")) or team_id,
                "nba_player_id": player,
                "on_min": None, "on_net": None, "off_min": None, "off_net": None,
            })
            if row["nba_team_id"] is None:
                raise ValueError("stats.nba.com row has no valid team id")
            row[f"{side}_min"] = _f(r.get("MIN"))
            row[f"{side}_net"] = _f(r.get("NET_RATING"))
    return list(merged.values())


def normalize_shots(sets: dict) -> list[dict]:
    out = []
    for r in sets["Shot_Chart_Detail"]:
        game_id = _s(r.get("GAME_ID"))
        event_id = _i(r.get("GAME_EVENT_ID"))
        if game_id is None or event_id is None:
            raise ValueError("stats.nba.com shot row has no game id or event id")
        out.append({
            "kind": "shot",
            "nba_team_id": _need_id(r.get("TEAM_ID"), "team id"),
            "nba_player_id": _need_id(r.get("PLAYER_ID"), "player id"),
            "game_id": game_id,
            "game_event_id": event_id,
            "loc_x": _i(r.get("LOC_X")),
            "loc_y": _i(r.get("LOC_Y")),
            "made": _flag(r.get("SHOT_MADE_FLAG")),
            "shot_type": _s(r.get("SHOT_TYPE")),
            "zone_basic": _s(r.get("SHOT_ZONE_BASIC")),
            "zone_area": _s(r.get("SHOT_ZONE_AREA")),
            "zone_range": _s(r.get("SHOT_ZONE_RANGE")),
            "distance_ft": _i(r.get("SHOT_DISTANCE")),
        })
    return out


def normalize_shot_league_zone(sets: dict) -> list[dict]:
    """League shooting by zone_basic. The API splits a zone by area and range, but the storage
    key is the zone name alone, so attempts and makes are summed per zone and the percentage is
    recomputed as fgm / fga (a straight average of the API's percentages would be wrong)."""
    totals: dict[str, list] = {}
    for r in sets["LeagueAverages"]:
        zone = _s(r.get("SHOT_ZONE_BASIC"))
        if zone is None:
            raise ValueError("stats.nba.com league row has no zone")
        fga, fgm = _i(r.get("FGA")), _i(r.get("FGM"))
        acc = totals.setdefault(zone, [0, 0, False])
        if fga is not None and fgm is not None:
            acc[0] += fga
            acc[1] += fgm
            acc[2] = True
    return [
        {"kind": "shot_league_zone", "zone_basic": zone, "fga": fga if seen else None,
         "fgm": fgm if seen else None, "fg_pct": (fgm / fga) if seen and fga else None}
        for zone, (fga, fgm, seen) in totals.items()
    ]


def normalize_player_info(sets: dict) -> list[dict]:
    out = []
    for r in sets["CommonPlayerInfo"]:
        team = _id(r.get("TEAM_ID"))
        out.append({
            "kind": "player_info",
            "nba_player_id": _need_id(r.get("PERSON_ID"), "player id"),
            "name": _s(r.get("DISPLAY_FIRST_LAST")),
            "birthdate": _birthdate(r.get("BIRTHDATE")),
            "position": _s(r.get("POSITION")),
            # TEAM_ID 0 means "no team" (free agent or retired), not a real team.
            "nba_team_id": None if team == "0" else team,
        })
    return out
