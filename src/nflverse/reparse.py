"""Force already-imported seasons to re-parse (unchanged upstream digests normally skip)."""
from __future__ import annotations

from typing import Iterable, Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from src.models import NflverseAsset

RESETTABLE = ("pbp", "ftn", "stats", "ngs", "ref", "participation")


def reset_digests(db: Session, datasets: Iterable[str] = ("pbp", "ftn"),
                  seasons: Optional[Iterable[int]] = None) -> int:
    """NULL sha256 on the named datasets (and seasons); state is untouched. Caller commits.

    With sha256 NULL the check no longer sees the asset as "active and unchanged", so it
    queues the partition and the import re-parses the archived file.
    """
    names = tuple(datasets)
    bad = [d for d in names if d not in RESETTABLE]
    if bad:
        raise ValueError(f"unknown nflverse dataset(s): {', '.join(bad)}")
    stmt = update(NflverseAsset).where(NflverseAsset.dataset.in_(names), NflverseAsset.sha256.is_not(None))
    if seasons is not None:
        stmt = stmt.where(NflverseAsset.partition.in_([str(int(s)) for s in seasons]))
    return db.execute(stmt.values(sha256=None)).rowcount or 0
