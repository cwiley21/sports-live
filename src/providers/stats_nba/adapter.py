"""stats.nba.com ANALYTICS adapter: one unit per call, cursor-resumable.

Units (see endpoints.py for the partition shapes):
  season:{label}:{type}:leaguedashteamstats    two calls (Advanced, Four Factors), one unit
  season:{label}:{type}:leaguedashplayerstats  one call
  season:{label}:{type}:{endpoint}:team:all    one team per call; the cursor holds the team index
  season:{label}:{type}:{endpoint}:team:{id}   exactly that one team, done in one call
  identity:player:{id}                         one commonplayerinfo lookup

Why one team per call: the league-wide lineup call is capped at 2,000 rows while a single team
alone returned 980 (14-NBA-API-EVAL.md), so the league-wide form would silently truncate.
Rows are plain dicts tagged by kind (see normalize.py). Requests go through http.get_json only;
the host never appears in this module. There is no budget: stats.nba.com has no quota, only the
pacing and breaker that http.py applies. Transport failures propagate as ProviderTransientError
subclasses so capability dispatch reports them as CapabilityUnavailable, never as empty data.
"""
from __future__ import annotations

import re

from src.config.settings import settings
from src.core.upstream import upstream_client
from src.nba_analytics import teams
from src.providers.base import AnalyticsBatch
from src.providers.stats_nba import endpoints, http, normalize, parse

_DIGITS = re.compile(r"^[0-9]{1,12}$")
_TEAM_ALL = ":team:all"


class RestartImport(ValueError):
    """The job's cursor can never succeed; the job runner clears it and restarts at unit 0.

    The runner checks the `reset_cursor` attribute, not the class, so this local class behaves
    like the Sportradar and nflverse ones without importing either provider.
    """

    reset_cursor = True


def team_ids() -> list[str]:
    """The 30 current NBA.com team ids, sorted so a saved cursor index always means the same team."""
    return sorted(teams.espn_to_nba(espn_id) for espn_id in teams.current_team_ids())


def _read_cursor(cursor) -> tuple:
    """(ids, index) from a saved cursor; (None, 0) for a fresh start. Bad cursors restart the job."""
    if not cursor:
        return None, 0
    ids, idx = cursor.get("teams"), cursor.get("team_index")
    if (
        not isinstance(ids, list) or not ids
        or not all(isinstance(t, str) and _DIGITS.match(t) for t in ids)
        or isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(ids)
    ):
        raise RestartImport("stats.nba.com cursor is invalid")
    return ids, idx


def _parse(partition_key) -> tuple:
    """(Partition, all_teams). A `:team:all` suffix is the cursor-driven form of a team partition."""
    if isinstance(partition_key, str) and partition_key.endswith(_TEAM_ALL):
        probe = f"{partition_key[:-len('all')]}{team_ids()[0]}"
        part = endpoints.parse_partition(probe)  # validates label, season type and endpoint scope
        return part, True
    return endpoints.parse_partition(partition_key), False


class StatsNbaAdapter:
    async def fetch_analytics(self, sport, *, partition_key, cursor=None, request_context=None) -> AnalyticsBatch:
        if sport != "nba":
            raise ValueError(f"stats.nba.com does not serve sport {sport!r}")
        part, all_teams = _parse(partition_key)
        if part.kind == "team_unit" and all_teams:
            ids, idx = _read_cursor(cursor)
            if ids is None:
                ids = team_ids()
            rows = await self._team_rows(part, ids[idx], request_context)
            return AnalyticsBatch(
                rows=tuple(rows),
                next_cursor={"teams": ids, "team_index": idx + 1},
                done=idx + 1 >= len(ids),
            )
        if part.kind == "team_unit":
            rows = await self._team_rows(part, part.team_id, request_context)
        elif part.kind == "identity":
            rows = await self._identity_rows(part, request_context)
        else:
            rows = await self._season_rows(part, request_context)
        return AnalyticsBatch(rows=tuple(rows), next_cursor={}, done=True)

    async def _get(self, client, endpoint, request_context, **params):
        """One allowlisted call; returns {set name: rows} with schema drift checked by parse."""
        built = endpoints.build_params(endpoint, **params)
        payload = await http.get_json(endpoint, built, client=client, request_context=request_context)
        measure = params.get("measure_type")
        required = endpoints.ENDPOINTS[endpoint].required_sets(measure)
        return parse.result_sets_to_rows(payload, required)

    async def _season_rows(self, part, request_context) -> list:
        common = {"season_label": part.label, "season_type": part.season_type}
        async with upstream_client(timeout=float(settings.nba_stats_read_timeout_seconds),
                                   provider="nba_stats") as client:
            if part.endpoint == "leaguedashteamstats":
                advanced = await self._get(client, part.endpoint, request_context,
                                           measure_type="Advanced", **common)
                factors = await self._get(client, part.endpoint, request_context,
                                          measure_type="Four Factors", **common)
                return normalize.normalize_team_advanced(advanced) + normalize.normalize_team_four_factors(factors)
            if part.endpoint == "leaguedashplayerstats":
                sets = await self._get(client, part.endpoint, request_context, **common)
                return normalize.normalize_player_advanced(sets)
        raise ValueError("invalid stats.nba.com partition")

    async def _team_rows(self, part, team_id, request_context) -> list:
        common = {"season_label": part.label, "season_type": part.season_type, "team_id": team_id}
        async with upstream_client(timeout=float(settings.nba_stats_read_timeout_seconds),
                                   provider="nba_stats") as client:
            sets = await self._get(client, part.endpoint, request_context, **common)
        if part.endpoint == "leaguedashlineups":
            return normalize.normalize_lineups(sets)
        if part.endpoint == "teamplayeronoffdetails":
            return normalize.normalize_onoff(sets, team_id=team_id)
        if part.endpoint == "shotchartdetail":
            return normalize.normalize_shots(sets) + normalize.normalize_shot_league_zone(sets)
        raise ValueError("invalid stats.nba.com partition")

    async def _identity_rows(self, part, request_context) -> list:
        async with upstream_client(timeout=float(settings.nba_stats_read_timeout_seconds),
                                   provider="nba_stats") as client:
            sets = await self._get(client, part.endpoint, request_context, player_id=part.player_id)
        rows = normalize.normalize_player_info(sets)
        if any(r["nba_player_id"] != part.player_id for r in rows):
            raise ValueError("stats.nba.com returned a different player than requested")
        return rows
