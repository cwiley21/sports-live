"""Sportradar reference and season import job handlers (registration is added in plan 13-15).

Handlers never commit: rows and the cursor advance together inside the runner's transaction.
Nothing here logs values, keys or payloads.
"""
from __future__ import annotations

import json
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.analytics.store import write_value
from src.jobs.registry import BudgetRefused, FetchedUnit, JobContext
from src.providers.base import ProviderThrottled
from src.models import ProviderJob
from src.providers.sportradar.adapter import parse_partition
from src.sportradar import identity, values

PROVIDER = "sportradar"
SPORT = "nba"
# The trial quota is scarce and a rejected key must not be hammered: no automatic retry of any
# Sportradar call. Phase 11 admin retry resumes at the stored cursor.
SPORTRADAR_MAX_ATTEMPTS = 1
# A throttle (429 / 403 over-qps) means "slow down", not a failure: defer like a budget refusal so no
# attempt is consumed. Each retry still reserves budget, so the daily cap bounds repeated throttles.
THROTTLE_RETRY_SECONDS = 30
REPORT_KEYS = ("identity", "season_report")  # handler-owned cursor entries carried between units


def _add(into: dict, delta: dict) -> dict:
    for k, v in delta.items():
        if isinstance(v, dict):
            sub = into.get(k)
            into[k] = _add(sub if isinstance(sub, dict) else {}, v)
        else:
            into[k] = (into.get(k) if isinstance(into.get(k), (int, float)) else 0) + v
    return into


def merge_job_state(db: Session, job_id: int, key: str, delta: dict, unit: FetchedUnit) -> None:
    """Add `delta` (numeric, nested ok) into cursor_json[key]; every other key is preserved.

    The runner writes the next cursor before apply, so this reads that value on the same session
    and neither commits nor touches teams/team_index. The merged value is mirrored into
    unit.next_cursor (the runner makes it the in-memory cursor) so fetch can carry it to the next
    unit, whose cursor write would otherwise replace it.
    """
    raw = db.execute(select(ProviderJob.cursor_json).where(ProviderJob.id == job_id)).scalar_one_or_none()
    try:
        state = json.loads(raw) if raw else {}
    except ValueError:
        state = {}
    if not isinstance(state, dict):
        state = {}
    existing = state.get(key)
    state[key] = _add(existing if isinstance(existing, dict) else {}, delta)
    db.execute(update(ProviderJob).where(ProviderJob.id == job_id).values(cursor_json=json.dumps(state)))
    unit.next_cursor[key] = state[key]


class _SportradarHandler:
    provider = PROVIDER
    job_type = ""
    kind = ""

    def _partition(self, ctx: JobContext) -> str:
        key = ctx.partition_key or ""
        if parse_partition(key)[0] != self.kind:
            raise ValueError(f"{self.job_type} does not accept partition {key!r}")
        return key

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        self._partition(ctx)
        try:
            batch = await ctx.fetch_provider("fetch_analytics", sport=SPORT,
                                             partition_key=ctx.partition_key, cursor=ctx.cursor)
        except ProviderThrottled as exc:
            raise BudgetRefused(retry_after_seconds=THROTTLE_RETRY_SECONDS, message=str(exc)) from None
        await ctx.heartbeat()
        carried = {k: v for k, v in (ctx.cursor or {}).items() if k in REPORT_KEYS}
        return FetchedUnit(payload={"rows": list(batch.rows), "cursor_in": dict(ctx.cursor or {})},
                           next_cursor={**dict(batch.next_cursor or {}), **carried}, done=batch.done)

    def cursor_label(self, cursor) -> str:
        cursor = cursor if isinstance(cursor, dict) else {}
        teams, idx = cursor.get("teams"), cursor.get("team_index")
        if not isinstance(teams, list) or isinstance(idx, bool) or not isinstance(idx, int):
            return "Not started"
        return f"{self.label} {idx} of {len(teams)}"


class SportradarReferenceHandler(_SportradarHandler):
    job_type, kind, label = "sportradar_reference", "reference", "Roster"

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        self._partition(ctx)
        report, now = identity.IdentityReport(), ctx.now()
        for row in unit.payload["rows"]:
            if row["kind"] == "team":
                identity.link_team(db, row, report, now)
            elif row["kind"] == "roster":
                identity.link_roster(db, row, report, now)
        merge_job_state(db, ctx.job_id, "identity", report.to_dict(), unit)


class SportradarSeasonHandler(_SportradarHandler):
    job_type, kind, label = "sportradar_season", "season", "Team"

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        _, year, season_type = parse_partition(self._partition(ctx))
        now, written, unchanged, skipped, no_data = ctx.now(), 0, 0, 0, 0
        for row in unit.payload["rows"]:
            if row["kind"] == "team":  # unit 0: self-sufficient team keys
                identity.link_team(db, row, identity.IdentityReport(), now)
            elif row["kind"] == "team_missing":  # PST 404: team has no playoff statistics
                no_data += 1
            elif row["kind"] == "team_stats":
                team_key = identity.team_entity_key(db, row["team"]["uuid"])
                player_keys = identity.player_entity_keys(db, [p["uuid"] for p in row["players"]])
                built, missing = values.build_values(
                    row, team_key=team_key, player_keys=player_keys, season_year=year,
                    season_type=season_type, job_id=ctx.job_id, now=now)
                skipped += missing
                for v in built:
                    if write_value(db, v).inserted:
                        written += 1
                    else:
                        unchanged += 1
        merge_job_state(db, ctx.job_id, "season_report",
                        {"written": written, "unchanged": unchanged, "skipped_unlinked_players": skipped,
                         "teams_without_data": no_data}, unit)


HANDLERS = (SportradarReferenceHandler, SportradarSeasonHandler)
