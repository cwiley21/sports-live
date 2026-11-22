"""Reviewed NBA team table keyed on the NBA.com reference id.

Teams link to the app only through the ESPN team id. Abbreviations differ between providers
(ESPN uses GS/NY/NO/SA/UTAH/WSH, NBA.com and Sportradar use GSW/NYK/NOP/SAS/UTA/WAS), so
abbreviations are never compared across providers. The Sportradar alias is a cross-check only.
"""

from __future__ import annotations

from typing import NamedTuple


class UnknownTeamCode(ValueError):
    """A reference or alias is not in the reviewed table, or the pair disagrees."""


class NbaTeam(NamedTuple):
    espn_id: str
    sr_alias: str
    nba_abbr: str
    display_name: str


_ROWS = (
    ("1610612737", "1", "ATL", "Atlanta Hawks"),
    ("1610612738", "2", "BOS", "Boston Celtics"),
    ("1610612740", "3", "NOP", "New Orleans Pelicans"),
    ("1610612741", "4", "CHI", "Chicago Bulls"),
    ("1610612739", "5", "CLE", "Cleveland Cavaliers"),
    ("1610612742", "6", "DAL", "Dallas Mavericks"),
    ("1610612743", "7", "DEN", "Denver Nuggets"),
    ("1610612765", "8", "DET", "Detroit Pistons"),
    ("1610612744", "9", "GSW", "Golden State Warriors"),
    ("1610612745", "10", "HOU", "Houston Rockets"),
    ("1610612754", "11", "IND", "Indiana Pacers"),
    ("1610612746", "12", "LAC", "LA Clippers"),
    ("1610612747", "13", "LAL", "Los Angeles Lakers"),
    ("1610612748", "14", "MIA", "Miami Heat"),
    ("1610612749", "15", "MIL", "Milwaukee Bucks"),
    ("1610612750", "16", "MIN", "Minnesota Timberwolves"),
    ("1610612751", "17", "BKN", "Brooklyn Nets"),
    ("1610612752", "18", "NYK", "New York Knicks"),
    ("1610612753", "19", "ORL", "Orlando Magic"),
    ("1610612755", "20", "PHI", "Philadelphia 76ers"),
    ("1610612756", "21", "PHX", "Phoenix Suns"),
    ("1610612757", "22", "POR", "Portland Trail Blazers"),
    ("1610612758", "23", "SAC", "Sacramento Kings"),
    ("1610612759", "24", "SAS", "San Antonio Spurs"),
    ("1610612760", "25", "OKC", "Oklahoma City Thunder"),
    ("1610612762", "26", "UTA", "Utah Jazz"),
    ("1610612764", "27", "WAS", "Washington Wizards"),
    ("1610612761", "28", "TOR", "Toronto Raptors"),
    ("1610612763", "29", "MEM", "Memphis Grizzlies"),
    ("1610612766", "30", "CHA", "Charlotte Hornets"),
)

# Sportradar alias equals the NBA.com abbreviation (assumption A10). A mismatch on the first
# live import must fail loudly through verify_pair, never be guessed.
NBA_TEAMS: dict[str, NbaTeam] = {
    reference: NbaTeam(espn_id, abbr, abbr, name) for reference, espn_id, abbr, name in _ROWS
}

_BY_ALIAS: dict[str, str] = {team.sr_alias: ref for ref, team in NBA_TEAMS.items()}
_BY_ESPN: dict[str, NbaTeam] = {team.espn_id: team for team in NBA_TEAMS.values()}


def resolve_by_reference(reference: str) -> str:
    team = NBA_TEAMS.get(str(reference).strip()) if reference is not None else None
    if team is None:
        raise UnknownTeamCode(f"unknown NBA team reference: {reference!r}")
    return team.espn_id


def resolve_by_alias(alias: str) -> str:
    key = alias.strip().upper() if isinstance(alias, str) else ""
    reference = _BY_ALIAS.get(key)
    if reference is None:
        raise UnknownTeamCode(f"unknown NBA team alias: {alias!r}")
    return NBA_TEAMS[reference].espn_id


def verify_pair(reference: str, alias: str) -> str:
    """Return the ESPN id only when the reference and the alias point at the same team."""
    by_ref = resolve_by_reference(reference)
    by_alias = resolve_by_alias(alias)
    if by_ref != by_alias:
        raise UnknownTeamCode(f"NBA team reference {reference!r} and alias {alias!r} disagree")
    return by_ref


def team_display(espn_id: str) -> tuple[str, str]:
    team = _BY_ESPN.get(str(espn_id).strip())
    if team is None:
        raise UnknownTeamCode(f"unknown ESPN team id: {espn_id!r}")
    return team.display_name, team.nba_abbr


def all_espn_ids() -> frozenset[str]:
    return frozenset(_BY_ESPN)
