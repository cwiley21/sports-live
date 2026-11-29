"""nflverse dataset job handlers (Phase 11 job engine, plan 12-13).

One handler class per dataset (pbp, stats, ngs, ftn, participation, ref) plus the per-season mirror handler.
fetch() talks to the provider (no session open); apply() only stages rows or, on the done unit,
swaps them into the live tables inside the runner's transaction. Nothing here commits.

Ordering rule: ref:all must be imported before any season partition so rollups can filter on
completed games. The daily check and backfill ordering live in plan 24.
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.analytics.nfl import mirror
from src.config.settings import settings
from src.jobs.registry import FetchedUnit, JobContext, get_handler, register_handler
from src.jobs.runner import enqueue_job
from src.models import NflverseAsset, NflverseGame, NflverseNgs, NflversePlay, ProviderJob
from src.nflverse import identity, load, rollup
from src.providers.nflverse.adapter import RestartImport, change_key, combined_digest, required_assets

logger = logging.getLogger(__name__)

PROVIDER = "nflverse"
MIRROR_JOB = "nflverse_mirror"
CHECK_JOB = "nflverse_check"
FIRST_FTN_SEASON = 2022
# An import job that used up its attempts is revived by the daily check after this cool-off.
EXHAUSTED_RETRY_AFTER = timedelta(hours=12)


def plays_seasons(db: Session) -> list:
    return sorted(r[0] for r in db.execute(select(NflversePlay.season).distinct()))


def current_season(db: Session) -> Optional[int]:
    return db.scalar(select(func.max(NflversePlay.season)))


def games_fingerprint(db: Session) -> dict:
    """{season: (scored games, sum of scores)} for completed games."""
    total = func.sum(NflverseGame.home_score + func.coalesce(NflverseGame.away_score, 0))
    rows = db.execute(select(NflverseGame.season, func.count(), total)
                      .where(NflverseGame.home_score.is_not(None)).group_by(NflverseGame.season))
    return {int(s): (int(n), int(t or 0)) for s, n, t in rows}


def ngs_fingerprint(db: Session) -> dict:
    """{season: (row count, rounded sums of the main NGS values and of the sample-size columns)}.

    The sample sizes (attempts, targets, receptions, rush_attempts) are the mirrored n and the
    cohort n, so a correction to them alone must also mark the season as changed. Each sum is
    kept separately so a change in one column cannot be cancelled by another.
    """
    c = func.coalesce
    columns = (NflverseNgs.avg_time_to_throw, NflverseNgs.avg_separation,
               NflverseNgs.avg_yac_above_expectation, NflverseNgs.rush_yards_over_expected_per_att,
               NflverseNgs.attempts, NflverseNgs.targets, NflverseNgs.receptions,
               NflverseNgs.rush_attempts)
    sums = [func.sum(c(col, 0)) for col in columns]
    rows = db.execute(select(NflverseNgs.season, func.count(), *sums).group_by(NflverseNgs.season))
    return {int(r[0]): (int(r[1]),) + tuple(round(float(t or 0), 6) for t in r[2:]) for r in rows}


def changed_seasons(before: dict, after: dict) -> set:
    return {s for s in set(before) | set(after) if before.get(s) != after.get(s)}


def queue_mirror(ctx: JobContext, db: Session, season: int) -> None:
    """A JobAlreadyQueued case returns the existing row, so this is a no-op when one is pending."""
    enqueue_job(db, PROVIDER, MIRROR_JOB, f"mirror:{season}", run_after=ctx.now(), now=ctx.now())


class NflverseDatasetHandler:
    provider = PROVIDER
    job_type = ""
    dataset = ""

    def _partition(self, ctx: JobContext) -> str:
        key = ctx.partition_key or ""
        if key.partition(":")[0] != self.dataset:
            raise ValueError(f"{self.job_type} partition must start with '{self.dataset}:'")
        return key

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        self._partition(ctx)
        batch = await ctx.fetch_provider("fetch_analytics", sport="nfl",
                                         partition_key=ctx.partition_key, cursor=ctx.cursor)
        await ctx.heartbeat()
        return FetchedUnit(
            payload={"rows": list(batch.rows), "cursor_in": dict(ctx.cursor or {}),
                     "cursor_out": dict(batch.next_cursor or {})},
            next_cursor=batch.next_cursor, done=batch.done)

    def _season(self, partition: str) -> int:
        return int(partition.split(":")[-1])

    def snapshot(self, db: Session, partition: str):
        """Fingerprint taken before the swap (ref and ngs override)."""
        return None

    def post_process(self, ctx: JobContext, db: Session, partition: str, before) -> None:
        return None

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        partition = self._partition(ctx)
        cur_in, cur_out = unit.payload["cursor_in"], unit.payload["cursor_out"]
        now = ctx.now()
        apart = partition.partition(":")[2]  # assets are keyed '2025' / 'all' (what readers look up)
        if "digest" not in cur_in:
            load.begin_generation(
                db, self.dataset, apart, digest=cur_out["digest"], size=int(cur_out["size"]),
                header_hash=cur_out["header_hash"], row_total=int(cur_out["row_total"]),
                release_updated_at=cur_out.get("release_updated_at") or now, now=now)
            return
        asset = db.get(NflverseAsset, (self.dataset, apart))
        if asset is not None and asset.state == "active" and asset.sha256 == cur_out.get("digest"):
            return  # same digest already live: nothing was staged
        if asset is None or asset.state != "staged" or asset.upstream_sha256 != cur_out.get("digest"):
            raise RestartImport(f"no staged generation for {partition}; restart the job")
        rows = unit.payload["rows"]
        if rows:
            load.stage_chunk(db, self.dataset, apart, asset.generation,
                             int(cur_in.get("offset", 0)), rows)
        if unit.done:
            before = self.snapshot(db, partition)
            load.finalize_generation(db, self.dataset, apart, asset.generation, now=now)
            self.post_process(ctx, db, partition, before)


class SeasonHandler(NflverseDatasetHandler):
    """pbp, stats and ftn: rebuild the rollups of ONE season, then queue its mirror job."""

    def post_process(self, ctx, db, partition, before) -> None:
        season = self._season(partition)
        rollup.rebuild_season(db, season)
        queue_mirror(ctx, db, season)


class PbpHandler(SeasonHandler):
    job_type, dataset = "nflverse_pbp", "pbp"


class StatsHandler(SeasonHandler):
    job_type, dataset = "nflverse_stats", "stats"


class FtnHandler(SeasonHandler):
    job_type, dataset = "nflverse_ftn", "ftn"


class ParticipationHandler(SeasonHandler):
    """Participation (route, pressure, coverage). Off unless nflverse_participation_enabled is set:
    a hand-queued job is refused, so the dataset cannot be imported without explicit approval.
    It feeds no rollup yet, so nothing is rebuilt and no mirror job is queued."""

    job_type, dataset = "nflverse_participation", "participation"

    @staticmethod
    def _require_enabled() -> None:
        if not settings.nflverse_participation_enabled:
            raise ValueError("participation disabled")

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        self._require_enabled()
        return await super().fetch(ctx)

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        self._require_enabled()
        super().apply(ctx, db, unit)

    def post_process(self, ctx, db, partition, before) -> None:
        return None


class NgsHandler(NflverseDatasetHandler):
    job_type, dataset = "nflverse_ngs", "ngs"

    def snapshot(self, db, partition):
        return ngs_fingerprint(db)

    def post_process(self, ctx, db, partition, before) -> None:
        seasons = changed_seasons(before or {}, ngs_fingerprint(db))
        current = current_season(db)
        if current is not None:
            seasons.add(current)
        for season in sorted(seasons):
            queue_mirror(ctx, db, season)


class RefHandler(NflverseDatasetHandler):
    """Players and games: link, persist the identity report, rebuild only seasons whose
    completed games changed plus the current one (one rebuild_season call per season)."""

    job_type, dataset = "nflverse_ref", "ref"

    def snapshot(self, db, partition):
        return games_fingerprint(db)

    def post_process(self, ctx, db, partition, before) -> None:
        report = identity.link_reference(db, ctx.now())
        identity.persist_report(db, report)
        seasons = changed_seasons(before or {}, games_fingerprint(db))
        current = current_season(db)
        if current is not None:
            seasons.add(current)
        for season in sorted(seasons & set(plays_seasons(db))):
            rollup.rebuild_season(db, season)
            queue_mirror(ctx, db, season)


class NflverseMirrorHandler:
    """One season per job (partition mirror:<season>); no provider call at all."""

    provider = PROVIDER
    job_type = MIRROR_JOB

    @staticmethod
    def _season(ctx: JobContext) -> int:
        kind, _, raw = (ctx.partition_key or "").partition(":")
        if kind != "mirror" or not raw.isdigit():
            raise ValueError("nflverse_mirror partition must be 'mirror:<season>'")
        season = int(raw)
        if not int(settings.nflverse_first_season) <= season <= ctx.now().year + 1:
            raise ValueError("nflverse_mirror season out of range")
        return season

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        self._season(ctx)
        return FetchedUnit(payload={}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        season = self._season(ctx)
        result = mirror.mirror_season(db, season, now=ctx.now(), job_id=ctx.job_id)
        logger.info("nflverse_mirror %s: %s", season, result)


def _asset_partition(partition: str) -> tuple:
    dataset, _, tail = partition.partition(":")
    return dataset, tail


def upstream_digests(rows) -> dict:
    """{partition: combined digest} from check:all rows, for partitions whose required assets are
    all listed. The digest combines whichever assets are present, so an optional asset (the
    postseason stats file) changes it when it is published and the partition is re-imported.
    Each asset contributes its change_key (the sha256, or a size/updated_at key when GitHub lists
    no digest), the same value the adapter's first unit puts in the cursor."""
    out = {}
    for partition, keys in _listed_keys(rows).items():
        if _gated(partition):
            continue
        if _gap(partition, keys) is None:
            out[partition] = combined_digest(keys.values())
    return out


def _gated(partition: str) -> bool:
    """Participation partitions are invisible to the check while the setting is off."""
    return partition.startswith("participation:") and not settings.nflverse_participation_enabled


def _listed_keys(rows) -> dict:
    grouped: dict = {}
    for row in rows:
        if _gated(row["partition"]):
            continue
        grouped.setdefault(row["partition"], {})[row["asset"]] = change_key(
            row["asset"], row.get("digest"), row.get("size"), row.get("updated_at"))
    return grouped


def _gap(partition: str, keys: dict) -> Optional[str]:
    """Why a listed partition cannot be imported, or None when it can."""
    dataset, tail = _asset_partition(partition)
    missing = required_assets(dataset, int(tail) if tail.isdigit() else None) - set(keys)
    if missing:
        return "not yet published: " + ", ".join(sorted(missing))
    unverifiable = sorted(name for name, key in keys.items() if key is None)
    if unverifiable:
        return "no digest or size to verify: " + ", ".join(unverifiable)
    return None


def import_gaps(rows) -> dict:
    """{partition: reason} for listed partitions the backfill wants but cannot import."""
    gaps = {p: r for p, keys in _listed_keys(rows).items() if (r := _gap(p, keys)) is not None}
    wanted = set(wanted_partitions({**upstream_digests(rows), **dict.fromkeys(gaps, "")}))
    return {p: r for p, r in gaps.items() if p in wanted}


def wanted_partitions(upstream: dict) -> list:
    """Import order: ref, current-season pbp/ftn/stats, ngs, then older seasons newest first."""
    pbp = [int(p.split(":")[1]) for p in upstream if p.startswith("pbp:")]
    if not pbp:
        return [p for p in ("ref:all", "ngs:all") if p in upstream]
    current, first = max(pbp), int(settings.nflverse_first_season)
    order = ["ref:all"]
    for season in range(current, first - 1, -1):
        if season == current:
            order += [f"pbp:{season}", f"ftn:{season}", f"stats:{season}", f"participation:{season}", "ngs:all"]
        else:
            order += [f"pbp:{season}", f"ftn:{season}", f"stats:{season}", f"participation:{season}"]
    return [p for p in order if p in upstream and not (p.startswith("ftn:") and int(p[4:]) < FIRST_FTN_SEASON)
            and not _gated(p)]


def _revive_exhausted(db: Session, job_type: str, partition: str, digest: str, run_after, now) -> bool:
    """Requeue an import job that used up its attempts, from a clean cursor.

    A failed row stays in the active set, so enqueue_job would keep returning it and the
    partition would never import again. The daily check revives it once it has cooled off for
    EXHAUSTED_RETRY_AFTER, or at once when upstream now lists a different digest than the one
    its cursor was importing.
    """
    job = db.scalars(select(ProviderJob).where(
        ProviderJob.provider == PROVIDER, ProviderJob.job_type == job_type,
        ProviderJob.partition_key == partition, ProviderJob.status == "failed")).first()
    if job is None or (job.attempts or 0) < (job.max_attempts or 0):
        return False
    try:
        cursor = json.loads(job.cursor_json) if job.cursor_json else {}
    except ValueError:
        cursor = {}
    tried = cursor.get("digest") if isinstance(cursor, dict) else None
    cooled = job.updated_at is None or now - job.updated_at >= EXHAUSTED_RETRY_AFTER
    if not cooled and (tried is None or tried == digest):
        return False
    job.status, job.attempts, job.cursor_json, job.last_error = "queued", 0, None, None
    job.run_after, job.lease_owner, job.lease_expires_at = run_after, None, None
    job.finished_at, job.updated_at = None, now
    return True


class NflverseCheckHandler:
    """Daily poll: record upstream digests, enqueue imports only for partitions that changed."""

    provider = PROVIDER
    job_type = CHECK_JOB

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]:
        batch = await ctx.fetch_provider("fetch_analytics", sport="nfl", partition_key="check:all", cursor={})
        await ctx.heartbeat()
        return FetchedUnit(payload={"rows": list(batch.rows)}, next_cursor={}, done=True)

    def apply(self, ctx: JobContext, db: Session, unit: FetchedUnit) -> None:
        now = ctx.now()
        upstream = upstream_digests(unit.payload["rows"])
        queued = 0
        for index, partition in enumerate(wanted_partitions(upstream)):
            dataset, tail = _asset_partition(partition)
            asset = db.get(NflverseAsset, (dataset, tail))
            if asset is None:
                asset = NflverseAsset(dataset=dataset, partition=tail, generation=0, state="pending")
                db.add(asset)
            # upstream_seen_at is when this digest was FIRST seen (the unapplied-digest stale rule
            # measures from it). A staged import checks its cursor against upstream_sha256.
            if asset.state != "staged" and asset.upstream_sha256 != upstream[partition]:
                asset.upstream_sha256, asset.upstream_seen_at = upstream[partition], now
            if asset.state == "active" and asset.sha256 == upstream[partition]:
                continue
            run_after = now + timedelta(seconds=index)
            job_type = f"nflverse_{dataset}"
            if _revive_exhausted(db, job_type, partition, upstream[partition], run_after, now):
                queued += 1
                continue
            _, created = enqueue_job(db, PROVIDER, job_type, partition, run_after=run_after, now=now)
            queued += 1 if created else 0
        logger.info("nflverse_check: %d import job(s) queued", queued)
        self._report_gaps(db, import_gaps(unit.payload["rows"]))

    @staticmethod
    def _report_gaps(db: Session, gaps: dict) -> None:
        """A partition the check cannot import is never silent: it is logged, and when it has no
        live generation its manifest row is marked failed with the reason in report_json, so
        the admin import report shows the gap. A live generation is left untouched."""
        for partition, reason in sorted(gaps.items()):
            dataset, tail = _asset_partition(partition)
            logger.warning("nflverse_check: cannot import %s (%s)", partition, reason)
            asset = db.get(NflverseAsset, (dataset, tail))
            if asset is None:
                asset = NflverseAsset(dataset=dataset, partition=tail, generation=0)
                db.add(asset)
            if asset.activated_at is None and asset.state != "staged":
                asset.state, asset.report_json = "failed", json.dumps({"import_gap": reason})

def enqueue_nflverse_check(session_factory, now=None) -> bool:
    """Scheduler entry point; a no-op unless nflverse is enabled."""
    if not settings.nflverse_enabled:
        return False
    with session_factory() as db:
        _, created = enqueue_job(db, PROVIDER, CHECK_JOB, "all", now=now)
        db.commit()
    return created


HANDLERS = (PbpHandler, StatsHandler, NgsHandler, FtnHandler, ParticipationHandler, RefHandler, NflverseMirrorHandler,
            NflverseCheckHandler)


def register() -> None:
    for cls in HANDLERS:
        if get_handler(PROVIDER, cls.job_type) is None:
            register_handler(cls())
