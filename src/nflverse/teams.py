"""Reviewed static NFL team table: nflverse codes to ESPN team ids, plus display info.

ESPN ids are the ids stored in Game.home_team_id / Player.current_team_id.
Names, colours and logo URLs for all 32 teams were checked against ESPN's
site/v2/sports/football/nfl/teams endpoint on 2026-11-10.
"""

from __future__ import annotations


class UnknownTeamCode(ValueError):
    """Raised for a team code or id that is not in the reviewed table."""


_CANONICAL = {
    "ATL": "1", "BUF": "2", "CHI": "3", "CIN": "4", "CLE": "5", "DAL": "6",
    "DEN": "7", "DET": "8", "GB": "9", "TEN": "10", "IND": "11", "KC": "12",
    "LV": "13", "LAR": "14", "MIA": "15", "MIN": "16", "NE": "17", "NO": "18",
    "NYG": "19", "NYJ": "20", "PHI": "21", "ARI": "22", "PIT": "23", "LAC": "24",
    "SF": "25", "SEA": "26", "TB": "27", "WSH": "28", "CAR": "29", "JAX": "30",
    "BAL": "33", "HOU": "34",
}

NFL_TEAM_ESPN_ID: dict[str, str] = {**_CANONICAL, "LA": "14", "WAS": "28"}

HISTORICAL_ALIASES = {"SD": "LAC", "OAK": "LV", "STL": "LAR"}

_DISPLAY_ALIASES = {"LA": "LAR", "WAS": "WSH"}


def normalise_abbr(code: str) -> str:
    """Map nflverse variants (LA, WAS) to the ESPN display code (LAR, WSH)."""
    c = (code or "").strip().upper()
    return _DISPLAY_ALIASES.get(c, c)


def canonical_abbr(code: str) -> str:
    """normalise_abbr plus relocated-team codes (SD->LAC, OAK->LV, STL->LAR) for seasons
    before the move, so a team's history keys on its current display code."""
    c = (code or "").strip().upper()
    return normalise_abbr(HISTORICAL_ALIASES.get(c, c))


def resolve_team(code: str, *, historical: bool = False) -> str:
    """Return the ESPN team id for an nflverse team code."""
    c = (code or "").strip().upper()
    if c in NFL_TEAM_ESPN_ID:
        return NFL_TEAM_ESPN_ID[c]
    if historical and c in HISTORICAL_ALIASES:
        return NFL_TEAM_ESPN_ID[HISTORICAL_ALIASES[c]]
    raise UnknownTeamCode(f"unknown NFL team code: {code!r}")


# abbr: (name, color, alternate_color). All 32 verified against ESPN's
# site/v2/sports/football/nfl/teams endpoint on 2026-11-10 (colours, names, logo URLs).
_NAMES = {
    "ARI": ("Arizona Cardinals", "a40227", "ffffff"),
    "ATL": ("Atlanta Falcons", "a71930", "000000"),
    "BAL": ("Baltimore Ravens", "29126f", "000000"),
    "BUF": ("Buffalo Bills", "00338d", "d50a0a"),
    "CAR": ("Carolina Panthers", "0085ca", "000000"),
    "CHI": ("Chicago Bears", "0b1c3a", "e64100"),
    "CIN": ("Cincinnati Bengals", "fb4f14", "000000"),
    "CLE": ("Cleveland Browns", "472a08", "ff3c00"),
    "DAL": ("Dallas Cowboys", "002a5c", "b0b7bc"),
    "DEN": ("Denver Broncos", "0a2343", "fc4c02"),
    "DET": ("Detroit Lions", "0076b6", "bbbbbb"),
    "GB": ("Green Bay Packers", "204e32", "ffb612"),
    "HOU": ("Houston Texans", "021018", "eb0028"),
    "IND": ("Indianapolis Colts", "003b75", "ffffff"),
    "JAX": ("Jacksonville Jaguars", "007487", "d7a22a"),
    "KC": ("Kansas City Chiefs", "e31837", "ffb612"),
    "LV": ("Las Vegas Raiders", "000000", "a5acaf"),
    "LAC": ("Los Angeles Chargers", "0080c6", "ffc20e"),
    "LAR": ("Los Angeles Rams", "003594", "ffd100"),
    "MIA": ("Miami Dolphins", "008e97", "fc4c02"),
    "MIN": ("Minnesota Vikings", "4f2683", "ffc62f"),
    "NE": ("New England Patriots", "002a5c", "c60c30"),
    "NO": ("New Orleans Saints", "d3bc8d", "000000"),
    "NYG": ("New York Giants", "003c7f", "c9243f"),
    "NYJ": ("New York Jets", "115740", "ffffff"),
    "PHI": ("Philadelphia Eagles", "06424d", "000000"),
    "PIT": ("Pittsburgh Steelers", "000000", "ffb612"),
    "SF": ("San Francisco 49ers", "aa0000", "b3995d"),
    "SEA": ("Seattle Seahawks", "002a5c", "69be28"),
    "TB": ("Tampa Bay Buccaneers", "bd1c36", "3e3a35"),
    "TEN": ("Tennessee Titans", "4495d2", "001532"),
    "WSH": ("Washington Commanders", "5a1414", "ffb612"),
}

_LOGO = "https://a.espncdn.com/i/teamlogos/nfl/500/{}.png"
_LOGO_DARK = "https://a.espncdn.com/i/teamlogos/nfl/500-dark/{}.png"

TEAM_INFO: dict[str, dict] = {
    _CANONICAL[abbr]: {
        "id": _CANONICAL[abbr],
        "abbr": abbr,
        "name": name,
        "color": color,
        "alternate_color": alt,
        "logo": _LOGO.format(abbr.lower()),
        "logo_dark": _LOGO_DARK.format(abbr.lower()),
    }
    for abbr, (name, color, alt) in _NAMES.items()
}


def team_info(espn_team_id: str) -> dict:
    """Display info for an ESPN team id (the single source for API team objects)."""
    try:
        return dict(TEAM_INFO[str(espn_team_id)])
    except KeyError:
        raise UnknownTeamCode(f"unknown ESPN team id: {espn_team_id!r}") from None
