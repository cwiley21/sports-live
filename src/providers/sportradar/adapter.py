"""Sportradar NBA ANALYTICS adapter: one request per unit, cursor-resumable.

AnalyticsBatch.rows carry parsed Sportradar records (plain dicts), not AnalyticsValueIn rows.
Units: hierarchy (unit 0), then one team per call. Paths are built only from allowlisted
partition parts and id-like cursor values. The API key is handled in http.py only.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone

from src.core.upstream import upstream_client
from src.providers.base import AnalyticsBatch
from src.providers.sportradar import http, parse, teams

SEASON_TYPES = frozenset({"REG", "PST", "PIT", "IST", "PRE"})
FIRST_SEASON = 2013
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{5,63}$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SEASON = re.compile(r"^season:(\d{4}):([A-Z]{3})$")


class RestartImport(ValueError):
    """The job's cursor can never succeed; the job runner clears it and restarts at unit 0."""

    reset_cursor = True


def parse_partition(partition_key) -> tuple:
    """Return ('reference'|'check', None, None) or ('season', year, season_type)."""
    if partition_key == "reference:all":
        return "reference", None, None
    if partition_key == "check:all":
        return "check", None, None
    m = _SEASON.match(partition_key) if isinstance(partition_key, str) else None
    if not m:
        raise ValueError("invalid sportradar partition")
    year, stype = int(m.group(1)), m.group(2)
    if stype not in SEASON_TYPES or year < FIRST_SEASON or year > datetime.now(timezone.utc).year + 1:
        raise ValueError("sportradar season or season type out of range")
    return "season", year, stype


def _read_cursor(cursor) -> tuple:
    cursor = cursor or {}
    if not cursor:
        return None, 0
    ids, idx = cursor.get("teams"), cursor.get("team_index")
    if (
        not isinstance(ids, list) or not ids
        or not all(isinstance(t, str) and _ID.match(t) for t in ids)
        or isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(ids)
    ):
        raise RestartImport("sportradar cursor is invalid")
    return ids, idx


def _check_date(cursor) -> date:
    value = (cursor or {}).get("date")
    if not isinstance(value, str) or not _DATE.match(value):
        raise ValueError("check:all needs a date cursor (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("check:all date is not a valid date") from None


class SportradarAdapter:
    async def fetch_analytics(self, sport, *, partition_key, cursor, request_context) -> AnalyticsBatch:
        if sport != "nba":
            raise ValueError(f"sportradar does not serve sport {sport!r}")
        kind, year, stype = parse_partition(partition_key)
        if kind == "check":
            day = _check_date(cursor)
            path = f"games/{day.year:04d}/{day.month:02d}/{day.day:02d}/schedule.json"
            async with upstream_client(timeout=10.0, provider="sportradar") as client:
                payload = await http.get_json(client, path, request_context=request_context)
            rows = tuple({"kind": "game", **g} for g in parse.parse_schedule(payload))
            return AnalyticsBatch(rows=rows, next_cursor={}, done=True)
        ids, idx = _read_cursor(cursor)
        async with upstream_client(timeout=10.0, provider="sportradar") as client:
            if ids is None:
                return await self._hierarchy(client, request_context)
            uuid = ids[idx]
            if kind == "reference":
                path = f"teams/{uuid}/profile.json"
            else:
                path = f"seasons/{year}/{stype}/teams/{uuid}/statistics.json"
            try:
                payload = await http.get_json(client, path, request_context=request_context)
            except http.SportradarNotFound:
                if not (kind == "season" and stype == "PST"):
                    raise
                # Only playoff teams have PST statistics (and none do before the playoffs).
                # Sportradar's exact 404 behaviour here is unverified: skip this team and move on
                # rather than failing the whole import on the first non-playoff team.
                payload = None
        if payload is None:
            return AnalyticsBatch(
                rows=({"kind": "team_missing", "team": {"uuid": uuid}},),
                next_cursor={"teams": ids, "team_index": idx + 1},
                done=idx + 1 >= len(ids),
            )
        if kind == "reference":
            row = {"kind": "roster", **parse.parse_team_profile(payload)}
        else:
            row = {"kind": "team_stats", **parse.parse_team_statistics(payload)}
        if row["team"]["uuid"] != uuid:
            raise ValueError("sportradar returned a different team than requested")
        return AnalyticsBatch(
            rows=(row,),
            next_cursor={"teams": ids, "team_index": idx + 1},
            done=idx + 1 >= len(ids),
        )

    async def _hierarchy(self, client, request_context) -> AnalyticsBatch:
        payload = await http.get_json(client, "league/hierarchy.json", request_context=request_context)
        found = parse.parse_hierarchy(payload)
        rows = []
        for t in found:
            teams.verify_pair(t["reference"], t["alias"])
            rows.append({"kind": "team", **t})
        if not rows:
            raise ValueError("sportradar hierarchy listed no teams")
        return AnalyticsBatch(
            rows=tuple(rows),
            next_cursor={"teams": [t["uuid"] for t in found], "team_index": 0},
            done=False,
        )
