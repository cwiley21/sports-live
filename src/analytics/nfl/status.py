"""Partition-aware dataset and metric status for nflverse (RESEARCH Pattern 3).

Read-only: no writes, no network. Returns only the vocabulary usable|stale|missing|failed;
job error text never leaves this module.

Season-type policy: published shares (target_share, air_yards_share, wopr) and Next Gen
Stats metrics are unavailable under BOTH because shares cannot be pooled across season
types; NGS also has no POST rows. They report "missing" there.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.analytics.nfl.catalog import CATALOG, first_ftn_season, first_ryoe_season
from src.config.settings import settings
from src.models import NflverseAsset, ProviderHealth, ProviderJob

PROVIDER = "nflverse"
CHECK_JOB = "nflverse_check"
_RANK = {"usable": 0, "stale": 1, "failed": 2, "missing": 3}


def _split(dataset: str, partition: str) -> tuple[str, str]:
    """Return (asset partition, job partition_key) for 'pbp:2025' or '2025' style input."""
    part = str(partition)
    asset_part = part.split(":", 1)[1] if ":" in part else part
    job_key = part if ":" in part else f"{dataset}:{part}"
    return asset_part, job_key


def dataset_status(db: Session, dataset: str, partition: str, now: datetime) -> str:
    """Order: missing, failed, stale, usable.

    `failed` means there is no live generation and the latest import job failed. A failed
    refresh of a partition whose previous generation is still live does not hide that data: it
    stays usable until a freshness rule makes it stale (an unapplied upstream digest older than
    the threshold, or an unhealthy daily check). The failure itself is reported through provider
    health by the job runner.
    """
    asset_part, job_key = _split(dataset, partition)
    asset = db.get(NflverseAsset, (dataset, asset_part))
    if asset is None or asset.activated_at is None:
        latest = db.execute(
            select(ProviderJob.status)
            .where(ProviderJob.provider == PROVIDER, ProviderJob.partition_key == job_key)
            .order_by(ProviderJob.id.desc()).limit(1)
        ).scalar_one_or_none()
        return "failed" if latest == "failed" else "missing"
    health = db.get(ProviderHealth, (PROVIDER, CHECK_JOB))
    last = health.last_success_at if health is not None else None
    if last is None or now - last > timedelta(days=settings.nflverse_stale_after_days):
        return "stale"
    hours = settings.nflverse_unapplied_digest_hours
    if (asset.upstream_sha256 and asset.upstream_sha256 != asset.sha256
            and asset.upstream_seen_at is not None
            and now - asset.upstream_seen_at > timedelta(hours=hours)):
        return "stale"
    return "usable"


def _datasets_for(key: str, season: int) -> list[tuple[str, str]]:
    kind = CATALOG[key].source_kind
    s = str(season)
    if kind == "pbp":
        return [("pbp", s)]
    if kind == "published":
        return [("stats", s)]
    if kind == "ngs":
        return [("ngs", "all")]
    if kind == "ftn":
        return [("ftn", s), ("pbp", s)]
    raise ValueError(f"unknown source_kind {kind!r}")


def metric_season_status(db: Session, key: str, season: int, season_type: str,
                         now: datetime, *, has_value: bool) -> str:
    """Status of one metric for a season, combining dataset status with catalog gates."""
    entry = CATALOG[key]
    if key == "ngs_ryoe_per_att" and season < first_ryoe_season:
        return "missing"
    if entry.source_kind == "ftn" and season < first_ftn_season:
        return "missing"
    st = str(season_type).upper()
    if entry.source_kind in ("published", "ngs") and st == "BOTH":
        return "missing"
    if entry.source_kind == "ngs" and st == "POST":
        return "missing"
    worst = "usable"
    for dataset, part in _datasets_for(key, season):
        s = dataset_status(db, dataset, part, now)
        if _RANK[s] > _RANK[worst]:
            worst = s
    if worst == "usable" and not has_value:
        return "missing"
    return worst
