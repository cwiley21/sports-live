"""Reviewed static team tables: a fallback provider's team code -> ESPN team id.

Read-only lookups into the reviewed NFL (src/nflverse/teams.py) and NBA (sportradar NbaTeam)
tables. Teams link through the ESPN team id only; abbreviations are never compared across
providers' payloads. Unknown code or unsupported sport returns None (caller quarantines).
"""
from __future__ import annotations

from typing import Optional


def espn_team_id_for(sport: str, provider_team_code) -> Optional[str]:
    if provider_team_code is None:
        return None
    code = str(provider_team_code).strip()
    if not code:
        return None
    if sport == "nfl":
        from src.nflverse.teams import UnknownTeamCode, resolve_team, team_info
        try:
            espn_id = resolve_team(code, historical=True)
            team_info(espn_id)
            return espn_id
        except UnknownTeamCode:
            return None
    if sport == "nba":
        from src.providers.sportradar.teams import UnknownTeamCode, resolve_by_reference
        try:
            return resolve_by_reference(code)
        except UnknownTeamCode:
            return None
    return None
