"""Reviewed static table of the 30 current NBA teams: ESPN id, NBA.com TEAM_ID, display info.

Names, colours and logo URLs were checked against ESPN's site/v2/sports/basketball/nba/teams
endpoint on 2026-11-17 (all 30 names matched the Sportradar table and every logo URL pattern was
present in the feed). The team page never calls ESPN at request time; this table is static data.

Learner note: the games table holds 38 distinct home_team_id values, but only these 30 are real
current teams (the other 8 are historical or special-event ids), so every team query must filter
through current_team_ids() or phantom teams appear.

The NBA.com TEAM_ID / ESPN id pairs live in src.providers.sportradar.teams (not moved or edited
there, so its import path keeps working); this module imports them and adds colours and logos.
Colours are stored without a leading '#', the same convention as src.nflverse.teams.
ESPN abbreviations (GS, NY, NO, SA, UTAH, WSH) differ from NBA.com's; `abbr` here is the ESPN code.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.providers.sportradar.teams import NBA_TEAMS, UnknownTeamCode, resolve_by_reference

__all__ = [
    "TeamInfo", "TEAM_INFO", "UnknownTeamCode", "current_team_ids", "is_current_team",
    "nba_to_espn", "espn_to_nba", "espn_abbr", "team_info",
]


@dataclass(frozen=True)
class TeamInfo:
    id: str  # ESPN team id
    abbr: str  # ESPN abbreviation
    name: str
    color: str
    alternate_color: str
    logo: str
    logo_dark: str


_LOGO = "https://a.espncdn.com/i/teamlogos/nba/500/{}.png"
_LOGO_DARK = "https://a.espncdn.com/i/teamlogos/nba/500-dark/{}.png"

# ESPN id: (ESPN abbr, name, color, alternate_color)
_ROWS: dict[str, tuple[str, str, str, str]] = {
    "1": ("ATL", "Atlanta Hawks", "c8102e", "fdb927"),
    "2": ("BOS", "Boston Celtics", "008348", "ffffff"),
    "3": ("NO", "New Orleans Pelicans", "0a2240", "b4975a"),
    "4": ("CHI", "Chicago Bulls", "ce1141", "000000"),
    "5": ("CLE", "Cleveland Cavaliers", "860038", "bc945c"),
    "6": ("DAL", "Dallas Mavericks", "0064b1", "bbc4ca"),
    "7": ("DEN", "Denver Nuggets", "0e2240", "fec524"),
    "8": ("DET", "Detroit Pistons", "1d428a", "c8102e"),
    "9": ("GS", "Golden State Warriors", "fdb927", "1d428a"),
    "10": ("HOU", "Houston Rockets", "ce0e2d", "000000"),
    "11": ("IND", "Indiana Pacers", "0c2340", "ffd520"),
    "12": ("LAC", "LA Clippers", "12173f", "c8102e"),
    "13": ("LAL", "Los Angeles Lakers", "552583", "fdb927"),
    "14": ("MIA", "Miami Heat", "98002e", "000000"),
    "15": ("MIL", "Milwaukee Bucks", "00471b", "eee1c6"),
    "16": ("MIN", "Minnesota Timberwolves", "266092", "79bc43"),
    "17": ("BKN", "Brooklyn Nets", "000000", "ffffff"),
    "18": ("NY", "New York Knicks", "1d428a", "f58426"),
    "19": ("ORL", "Orlando Magic", "0150b5", "9ca0a3"),
    "20": ("PHI", "Philadelphia 76ers", "1d428a", "e01234"),
    "21": ("PHX", "Phoenix Suns", "29127a", "e56020"),
    "22": ("POR", "Portland Trail Blazers", "e03a3e", "000000"),
    "23": ("SAC", "Sacramento Kings", "5a2d81", "6a7a82"),
    "24": ("SA", "San Antonio Spurs", "000000", "c4ced4"),
    "25": ("OKC", "Oklahoma City Thunder", "007ac1", "ef3b24"),
    "26": ("UTAH", "Utah Jazz", "4e008e", "79a3dc"),
    "27": ("WSH", "Washington Wizards", "e31837", "002b5c"),
    "28": ("TOR", "Toronto Raptors", "d91244", "000000"),
    "29": ("MEM", "Memphis Grizzlies", "5d76a9", "12173f"),
    "30": ("CHA", "Charlotte Hornets", "008ca8", "1d1060"),
}

TEAM_INFO: dict[str, TeamInfo] = {
    espn_id: TeamInfo(espn_id, abbr, name, color, alt, _LOGO.format(abbr.lower()), _LOGO_DARK.format(abbr.lower()))
    for espn_id, (abbr, name, color, alt) in _ROWS.items()
}

_ESPN_TO_NBA: dict[str, str] = {team.espn_id: reference for reference, team in NBA_TEAMS.items()}

# Fail loudly at import if the reviewed colour table and the crosswalk ever disagree.
if set(TEAM_INFO) != set(_ESPN_TO_NBA):
    raise RuntimeError("NBA TEAM_INFO and the NBA.com crosswalk list different teams")


def current_team_ids() -> frozenset[str]:
    """ESPN ids of the 30 current teams; filter every team query through this."""
    return frozenset(TEAM_INFO)


def is_current_team(espn_id: str) -> bool:
    return str(espn_id).strip() in TEAM_INFO


def nba_to_espn(nba_team_id: str) -> str:
    """NBA.com TEAM_ID to ESPN team id; UnknownTeamCode for anything outside the 30."""
    return resolve_by_reference(str(nba_team_id))


def espn_to_nba(espn_id: str) -> str:
    """ESPN team id to NBA.com TEAM_ID; UnknownTeamCode for historical or special-event ids."""
    try:
        return _ESPN_TO_NBA[str(espn_id).strip()]
    except KeyError:
        raise UnknownTeamCode(f"unknown ESPN team id: {espn_id!r}") from None


def espn_abbr(espn_id: str) -> str:
    return team_info(espn_id).abbr


def team_info(espn_id: str) -> TeamInfo:
    try:
        return TEAM_INFO[str(espn_id).strip()]
    except KeyError:
        raise UnknownTeamCode(f"unknown ESPN team id: {espn_id!r}") from None
