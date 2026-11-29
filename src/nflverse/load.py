"""Stage-and-swap import for nflverse datasets (RESEARCH Pattern 1).

Rows are staged per generation in nflverse_stage (chunk-idempotent), then finalize_generation
validates and swaps them into the live tables inside the caller's transaction. Nothing here
commits: the job runner owns the commit, so a failure leaves the previous generation live.
Staged rows are the parse.* dicts; underscore-prefixed tag keys (`_file`, `_family`) are staging
metadata and are dropped before live inserts.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterator, NamedTuple, Optional

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from src.config.settings import settings
from src.models import (
    NflverseAsset,
    NflverseFtnPlay,
    NflverseGame,
    NflverseNgs,
    NflverseParticipation,
    NflversePlay,
    NflversePlayer,
    NflversePlayerStat,
    NflverseStage,
)

_SLICE = 2000
_DT_KEY = "$dt"


class Begin(NamedTuple):
    generation: int
    reason: str  # new | restage | unchanged


@dataclass
class LoadResult:
    inserted: int = 0
    deleted: int = 0
    unchanged_digest: bool = False
    report: dict = field(default_factory=dict)


def _naive(value) -> Optional[datetime]:
    """Naive UTC datetime from a datetime or ISO string (None passes through)."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _encode(obj):
    if isinstance(obj, datetime):
        return {_DT_KEY: obj.isoformat()}
    raise TypeError(f"cannot stage {type(obj).__name__}")


def _decode(obj):
    if len(obj) == 1 and _DT_KEY in obj:
        return datetime.fromisoformat(obj[_DT_KEY])
    return obj


def _see_upstream(asset: NflverseAsset, digest: str, now) -> None:
    """Record the upstream digest; upstream_seen_at keeps the time it was first seen."""
    if asset.upstream_sha256 != digest or asset.upstream_seen_at is None:
        asset.upstream_sha256, asset.upstream_seen_at = digest, now


def begin_generation(db: Session, dataset: str, partition: str, *, digest: str, size: int,
                     header_hash: str, row_total: int, release_updated_at, now,
                     force: bool = False) -> Begin:
    """Open a new staged generation, or report 'unchanged' when this digest is already active."""
    now = _naive(now)
    asset = db.get(NflverseAsset, (dataset, partition))
    if asset is None:
        asset = NflverseAsset(dataset=dataset, partition=partition, generation=0, state="pending")
        db.add(asset)
        reason = "new"
    else:
        reason = "restage"
        if not force and asset.state == "active" and asset.sha256 == digest:
            _see_upstream(asset, digest, now)
            return Begin(asset.generation or 0, "unchanged")
    asset.generation = (asset.generation or 0) + 1
    asset.state = "staged"
    _see_upstream(asset, digest, now)
    asset.size, asset.header_hash, asset.row_count = size, header_hash, row_total  # expected total
    asset.release_updated_at, asset.fetched_at = _naive(release_updated_at), now
    db.flush()
    db.execute(delete(NflverseStage).where(
        NflverseStage.dataset == dataset, NflverseStage.partition == partition,
        NflverseStage.generation < asset.generation))
    return Begin(asset.generation, reason)


def stage_chunk(db: Session, dataset: str, partition: str, generation: int, seq: int, rows) -> int:
    """Idempotently store one chunk: delete this (generation, seq), then insert 2000-row slices."""
    rows = list(rows)
    db.execute(delete(NflverseStage).where(
        NflverseStage.dataset == dataset, NflverseStage.partition == partition,
        NflverseStage.generation == generation, NflverseStage.seq == seq))
    payload = [
        {"dataset": dataset, "partition": partition, "generation": generation, "seq": seq,
         "row_json": json.dumps(rows[i:i + _SLICE], default=_encode, separators=(",", ":"))}
        for i in range(0, len(rows), _SLICE)
    ]
    if payload:
        db.execute(insert(NflverseStage), payload)
    return len(rows)


def read_stage(db: Session, dataset: str, partition: str, generation: int) -> Iterator[dict]:
    """Decoded staged rows in (seq, insertion) order."""
    stmt = (select(NflverseStage.row_json)
            .where(NflverseStage.dataset == dataset, NflverseStage.partition == partition,
                   NflverseStage.generation == generation)
            .order_by(NflverseStage.seq, NflverseStage.id))
    for (text,) in db.execute(stmt):
        yield from json.loads(text, object_hook=_decode)


# dataset -> [(model, tag key, tag value)]; a tag selects the staged rows that belong to a model
_TARGETS = {
    "pbp": [(NflversePlay, None, None)],
    "ftn": [(NflverseFtnPlay, None, None)],
    "participation": [(NflverseParticipation, None, None)],
    "stats": [(NflversePlayerStat, None, None)],
    "ngs": [(NflverseNgs, None, None)],
    "ref": [(NflversePlayer, "_file", "players"), (NflverseGame, "_file", "games")],
}
_SEASON_SCOPED = frozenset({"pbp", "ftn", "stats", "participation"})


def _model_for(dataset: str, row: dict):
    for model, key, value in _TARGETS[dataset]:
        if key is None or row.get(key) == value:
            return model
    raise ValueError(f"staged {dataset} row has no target table")


def _partition_season(dataset: str, partition: str) -> Optional[int]:
    if dataset not in _SEASON_SCOPED:
        return None
    return int(partition.split(":")[-1])


def _validate(db: Session, dataset: str, partition: str, generation: int, expected: int) -> dict:
    """Count rows, reject duplicate keys and foreign seasons. Runs before any delete."""
    season = _partition_season(dataset, partition)
    seen: dict = {}
    total = 0
    for row in read_stage(db, dataset, partition, generation):
        model = _model_for(dataset, row)
        keys = seen.setdefault(model, set())
        pk = tuple(row.get(c.name) for c in model.__table__.primary_key.columns)
        if any(v is None for v in pk):
            raise ValueError(f"staged {dataset} row has a null primary key")
        if pk in keys:
            raise ValueError(f"duplicate key in staged {dataset} rows")
        keys.add(pk)
        if season is not None and row.get("season") != season:
            raise ValueError(f"staged {dataset} row outside season {season}")
        total += 1
    if total != expected:
        raise ValueError(f"staged row count {total} != expected {expected} for {partition}")
    return {m.__tablename__: len(k) for m, k in seen.items()}


def _clean(model, row: dict) -> dict:
    cols = {c.name for c in model.__table__.columns}
    return {k: v for k, v in row.items() if k in cols}


def _delete_scope(db: Session, dataset: str, partition: str) -> int:
    season = _partition_season(dataset, partition)
    deleted = 0
    for model, _key, _value in _TARGETS[dataset]:
        stmt = delete(model)
        if season is not None:
            stmt = stmt.where(model.season == season)
        deleted += db.execute(stmt).rowcount or 0
    return deleted


def _insert_rows(db: Session, dataset: str, partition: str, generation: int) -> int:
    size = max(1, int(settings.nflverse_unit_rows))
    buffers: dict = {}
    inserted = 0

    def flush(model):
        nonlocal inserted
        if buffers.get(model):
            db.execute(insert(model), buffers[model])
            inserted += len(buffers[model])
            buffers[model] = []

    for row in read_stage(db, dataset, partition, generation):
        model = _model_for(dataset, row)
        buffers.setdefault(model, []).append(_clean(model, row))
        if len(buffers[model]) >= size:
            flush(model)
    for model in list(buffers):
        flush(model)
    return inserted


def finalize_generation(db: Session, dataset: str, partition: str, generation: int, *, now) -> LoadResult:
    """Validate the staged generation, then swap it into the live tables (no commit here)."""
    if dataset not in _TARGETS:
        raise ValueError(f"unknown nflverse dataset {dataset!r}")
    now = _naive(now)
    asset = db.get(NflverseAsset, (dataset, partition))
    if asset is None or asset.generation != generation or asset.state != "staged":
        raise ValueError(f"no staged generation {generation} for {partition}")
    by_table = _validate(db, dataset, partition, generation, int(asset.row_count or 0))
    deleted = _delete_scope(db, dataset, partition)
    inserted = _insert_rows(db, dataset, partition, generation)
    db.execute(delete(NflverseStage).where(
        NflverseStage.dataset == dataset, NflverseStage.partition == partition,
        NflverseStage.generation == generation))
    unchanged = asset.sha256 is not None and asset.sha256 == asset.upstream_sha256
    report = {"inserted": inserted, "deleted": deleted, "by_table": by_table, "generation": generation}
    asset.state, asset.sha256, asset.activated_at = "active", asset.upstream_sha256, now
    asset.row_count, asset.report_json = inserted, json.dumps(report)
    db.flush()
    return LoadResult(inserted=inserted, deleted=deleted, unchanged_digest=unchanged, report=report)
