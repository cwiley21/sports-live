"""Fixed allowlist of stats.nba.com endpoints, their full parameter sets and partition keys.

Nothing here is built from user input: endpoint names come from ENDPOINTS, season labels are
range-checked integers, ids are digit strings, and partition keys are matched against three
fixed shapes. The parameter sets follow nba_api (MIT, reference only, not a dependency); the
server expects every parameter to be present, even when empty.

Partition keys (job units):
  season:{label}:{REG|PST}:{endpoint}                  season-level (team and player stats)
  season:{label}:{REG|PST}:{endpoint}:team:{team_id}   per-team (lineups, on/off, shots)
  identity:player:{person_id}                          commonplayerinfo lookup
`label` is the ESPN end-year label (2026 is the 2025-26 season).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from src.config.settings import settings
from src.ingest.sports.nba import NBAParser

_NBA = NBAParser()
_DIGITS = re.compile(r"[0-9]{1,12}")
_PARTITION_SEASON = re.compile(r"season:([0-9]{4}):(REG|PST):([a-z0-9]+)(?::team:([0-9]{1,12}))?")
_PARTITION_IDENTITY = re.compile(r"identity:player:([0-9]{1,12})")
_SEASON_TYPES = {"REG": "Regular Season", "PST": "Playoffs"}

# Parameters shared by the league-dash style endpoints (nba_api defaults; empty string = unfiltered).
_DASH = {
    "College": "", "Conference": "", "Country": "", "DateFrom": "", "DateTo": "", "Division": "",
    "DraftPick": "", "DraftYear": "", "GameScope": "", "GameSegment": "", "Height": "", "ISTRound": "",
    "LastNGames": "0", "LeagueID": "00", "Location": "", "Month": "0", "OpponentTeamID": "0",
    "Outcome": "", "PORound": "0", "PaceAdjust": "N", "PerMode": "Totals", "Period": "0",
    "PlayerExperience": "", "PlayerPosition": "", "PlusMinus": "N", "Rank": "N", "SeasonSegment": "",
    "ShotClockRange": "", "StarterBench": "", "TwoWay": "0", "VsConference": "", "VsDivision": "",
}
_LINEUPS = {
    "Conference": "", "DateFrom": "", "DateTo": "", "Division": "", "GameID": "", "GameSegment": "",
    "GroupQuantity": "5", "LastNGames": "0", "LeagueID": "00", "Location": "", "Month": "0",
    "OpponentTeamID": "0", "Outcome": "", "PORound": "0", "PaceAdjust": "N", "PerMode": "Totals",
    "Period": "0", "PlusMinus": "N", "Rank": "N", "SeasonSegment": "", "ShotClockRange": "",
    "VsConference": "", "VsDivision": "",
}
_ONOFF = {
    "DateFrom": "", "DateTo": "", "GameSegment": "", "LastNGames": "0", "LeagueID": "00", "Location": "",
    "Month": "0", "OpponentTeamID": "0", "Outcome": "", "PORound": "0", "PaceAdjust": "N",
    "PerMode": "Totals", "Period": "0", "PlusMinus": "N", "Rank": "N", "SeasonSegment": "",
    "VsConference": "", "VsDivision": "",
}
_SHOTS = {
    "AheadBehind": "", "ClutchTime": "", "ContextMeasure": "FGA", "DateFrom": "", "DateTo": "",
    "EndPeriod": "", "EndRange": "", "GameID": "", "GameSegment": "", "LastNGames": "0",
    "LeagueID": "00", "Location": "", "Month": "0", "OpponentTeamID": "0", "Outcome": "",
    "Period": "0", "PlayerPosition": "", "PointDiff": "", "RangeType": "", "RookieYear": "",
    "SeasonSegment": "", "StartPeriod": "", "StartRange": "", "VsConference": "", "VsDivision": "",
}


@dataclass(frozen=True)
class Endpoint:
    """One allowlisted stats.nba.com endpoint.

    scope: "season" (no team), "team" (a TeamID is required) or "identity" (no season, a PlayerID).
    measures: allowed MeasureType values; the first is the default; empty means not applicable.
    required: {measure type or "": {result set name: required headers}}.
    """

    path: str
    scope: str
    defaults: dict
    measures: tuple
    required: dict

    def required_sets(self, measure_type: Optional[str] = None) -> dict:
        key = measure_type if measure_type in self.required else (self.measures[0] if self.measures else "")
        return {name: set(headers) for name, headers in self.required[key].items()}


_TEAM_ADV = {"TEAM_ID", "GP", "MIN", "OFF_RATING", "DEF_RATING", "NET_RATING", "PACE", "EFG_PCT",
             "TS_PCT", "TM_TOV_PCT", "POSS"}
# Confirmed against a captured payload (plan 14-09, 2026-11-17): Four Factors OPP_* columns.
_TEAM_FF = {"TEAM_ID", "GP", "MIN", "EFG_PCT", "TM_TOV_PCT", "OPP_EFG_PCT", "OPP_TOV_PCT"}
# Confirmed against a captured payload (plan 14-09, 2026-11-17): player Advanced columns.
_PLAYER_ADV = {"PLAYER_ID", "PLAYER_NAME", "TEAM_ID", "GP", "MIN", "TS_PCT", "EFG_PCT", "USG_PCT",
               "AST_PCT", "TM_TOV_PCT"}
_LINEUP_ADV = {"GROUP_ID", "GROUP_NAME", "TEAM_ID", "GP", "MIN", "OFF_RATING", "DEF_RATING", "NET_RATING"}
# Confirmed against a captured payload (plan 14-09, 2026-11-17): on/off set names, NET_RATING under Advanced.
_ONOFF_SET = {"VS_PLAYER_ID", "MIN", "NET_RATING"}
# Confirmed against a captured payload (plan 14-09, 2026-11-17): PlayerID=0 returns every shot for the team (A1).
_SHOT_ROWS = {"GAME_ID", "GAME_EVENT_ID", "PLAYER_ID", "TEAM_ID", "LOC_X", "LOC_Y", "SHOT_MADE_FLAG",
              "SHOT_TYPE", "SHOT_ZONE_BASIC", "SHOT_ZONE_AREA", "SHOT_ZONE_RANGE", "SHOT_DISTANCE"}
_SHOT_LEAGUE = {"SHOT_ZONE_BASIC", "FGA", "FGM", "FG_PCT"}
# Confirmed against a captured payload (plan 14-09, 2026-11-17): commonplayerinfo BIRTHDATE, POSITION, TEAM_ID.
_INFO = {"PERSON_ID", "DISPLAY_FIRST_LAST", "BIRTHDATE", "POSITION", "TEAM_ID"}

ENDPOINTS: dict[str, Endpoint] = {
    "leaguedashteamstats": Endpoint(
        "leaguedashteamstats", "season", {**_DASH, "TeamID": "0"}, ("Advanced", "Four Factors"),
        {"Advanced": {"LeagueDashTeamStats": _TEAM_ADV}, "Four Factors": {"LeagueDashTeamStats": _TEAM_FF}},
    ),
    "leaguedashplayerstats": Endpoint(
        "leaguedashplayerstats", "season", {**_DASH, "TeamID": "0", "Weight": ""}, ("Advanced",),
        {"Advanced": {"LeagueDashPlayerStats": _PLAYER_ADV}},
    ),
    "leaguedashlineups": Endpoint(
        "leaguedashlineups", "team", dict(_LINEUPS), ("Advanced",),
        {"Advanced": {"Lineups": _LINEUP_ADV}},
    ),
    "teamplayeronoffdetails": Endpoint(
        "teamplayeronoffdetails", "team", dict(_ONOFF), ("Advanced",),
        {"Advanced": {"PlayersOnCourtTeamPlayerOnOffDetails": _ONOFF_SET,
                      "PlayersOffCourtTeamPlayerOnOffDetails": _ONOFF_SET}},
    ),
    "shotchartdetail": Endpoint(
        "shotchartdetail", "team", dict(_SHOTS), (),
        {"": {"Shot_Chart_Detail": _SHOT_ROWS, "LeagueAverages": _SHOT_LEAGUE}},
    ),
    "commonplayerinfo": Endpoint(
        "commonplayerinfo", "identity", {"LeagueID": ""}, (),
        {"": {"CommonPlayerInfo": _INFO}},
    ),
}


def season_string(label: int) -> str:
    """ESPN end-year label to the stats.nba.com Season string (2026 -> "2025-26")."""
    if isinstance(label, bool) or not isinstance(label, int):
        raise ValueError("season label must be an integer")
    if label < int(settings.nba_first_season) or label > _NBA.current_espn_year() + 1:
        raise ValueError("season label out of range")
    return _NBA.season_label(label)


def season_type_param(season_type: str) -> str:
    try:
        return _SEASON_TYPES[season_type]
    except (KeyError, TypeError):
        raise ValueError("unsupported season type") from None


def _digits(value, what: str) -> str:
    text = str(value) if isinstance(value, int) and not isinstance(value, bool) else value
    if not isinstance(text, str) or not _DIGITS.fullmatch(text):
        raise ValueError(f"invalid {what}")
    return text


def build_params(
    name: str,
    *,
    season_label: Optional[int] = None,
    season_type: str = "REG",
    team_id=None,
    player_id=None,
    measure_type: Optional[str] = None,
) -> dict:
    """Full, fixed parameter dict for one allowlisted endpoint; every value is a str."""
    endpoint = ENDPOINTS.get(name) if isinstance(name, str) else None
    if endpoint is None:
        raise ValueError("unknown stats.nba.com endpoint")
    params = dict(endpoint.defaults)
    if endpoint.scope == "identity":
        if team_id is not None or season_label is not None:
            raise ValueError("commonplayerinfo takes only a player id")
        params["PlayerID"] = _digits(player_id, "player id")
        return params
    params["Season"] = season_string(season_label)
    params["SeasonType"] = season_type_param(season_type)
    if endpoint.measures:
        measure = measure_type if measure_type is not None else endpoint.measures[0]
        if measure not in endpoint.measures:
            raise ValueError("unsupported measure type")
        params["MeasureType"] = measure
    elif measure_type is not None:
        raise ValueError("unsupported measure type")
    if endpoint.scope == "team":
        params["TeamID"] = _digits(team_id, "team id")
    elif team_id is not None:
        raise ValueError("this endpoint is league-wide")
    if name == "shotchartdetail":
        params["PlayerID"] = "0" if player_id is None else _digits(player_id, "player id")
    elif player_id is not None:
        raise ValueError("this endpoint does not take a player id")
    return params


@dataclass(frozen=True)
class Partition:
    kind: str  # "season" | "team_unit" | "identity"
    endpoint: str
    label: Optional[int] = None
    season_type: Optional[str] = None
    team_id: Optional[str] = None
    player_id: Optional[str] = None


def parse_partition(key) -> Partition:
    """Parse one of the three fixed partition shapes; anything else raises ValueError."""
    if not isinstance(key, str):
        raise ValueError("invalid stats.nba.com partition")
    m = _PARTITION_IDENTITY.fullmatch(key)
    if m:
        return Partition("identity", "commonplayerinfo", player_id=m.group(1))
    m = _PARTITION_SEASON.fullmatch(key)
    if not m:
        raise ValueError("invalid stats.nba.com partition")
    label, season_type, name, team_id = int(m.group(1)), m.group(2), m.group(3), m.group(4)
    endpoint = ENDPOINTS.get(name)
    if endpoint is None or endpoint.scope == "identity":
        raise ValueError("invalid stats.nba.com partition")
    if (endpoint.scope == "team") != (team_id is not None):
        raise ValueError("invalid stats.nba.com partition")
    season_string(label)  # range check
    return Partition("team_unit" if team_id else "season", name, label, season_type, team_id)
