"""Snapshot built features into `pregame_feature_values` (D-03: keep exactly what was known at as_of).

Learner note (SQL). The table has a UNIQUE key on (game_id, side, feature_key, as_of). `INSERT ... ON CONFLICT DO NOTHING`
means: if that exact snapshot is already stored, quietly skip it. So writing the same build twice inserts
nothing the second time, and this code path can never rewrite a stored value (T-15-32). Unlike the five
insert-only lab tables, this table has no database trigger against UPDATE or DELETE (plan 15-01 did not add
one); the guarantee here is the unique key plus this writer, which never updates. A different as_of is a
different snapshot and is kept too.

Values: NaN is stored as NULL. `side` is always 'game' (every catalog feature is game level).
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Iterable, Optional

import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.lab.pregame.catalog import CATALOG
from src.models import PregameFeatureValue

SIDE = "game"
_CHUNK = 2000  # rows per INSERT statement (5 bound parameters each, far below the driver limit)


def _py(value) -> Optional[float]:
    if value is None or (isinstance(value, float) and math.isnan(value)) or pd.isna(value):
        return None
    return float(value)


def persist_features(db, features: pd.DataFrame, *, built_at: datetime) -> int:
    """Store one row per (game_id, 'game', feature_key, as_of); returns how many rows were newly inserted."""
    keys = [c for c in features.columns if c in CATALOG]
    rows = []
    for game_id, record in features.iterrows():
        as_of = pd.Timestamp(record["as_of"]).to_pydatetime()
        for key in keys:
            rows.append({"game_id": game_id, "side": SIDE, "feature_key": key, "value": _py(record[key]),
                         "as_of": as_of, "built_at": built_at})
    inserted = 0
    try:
        for start in range(0, len(rows), _CHUNK):
            stmt = (pg_insert(PregameFeatureValue)
                    .values(rows[start:start + _CHUNK])
                    .on_conflict_do_nothing(constraint="uq_pregame_feature_value"))
            inserted += max(db.execute(stmt).rowcount or 0, 0)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return inserted


def load_features(db, game_ids: Iterable[str], as_of: Optional[datetime] = None) -> pd.DataFrame:
    """The stored snapshot as a wide frame: index game_id, one column per feature key, plus `as_of`.

    With `as_of` given, only that snapshot is read; otherwise each game's most recent snapshot is returned.
    """
    ids = list(dict.fromkeys(game_ids))
    stmt = select(PregameFeatureValue.game_id, PregameFeatureValue.feature_key, PregameFeatureValue.value,
                  PregameFeatureValue.as_of).where(PregameFeatureValue.game_id.in_(ids),
                                                   PregameFeatureValue.side == SIDE)
    if as_of is not None:
        stmt = stmt.where(PregameFeatureValue.as_of == as_of)
    rows = db.execute(stmt).all()
    db.commit()  # read finished; do not leave the transaction open
    if not rows:
        return pd.DataFrame(index=pd.Index([], name="game_id"))
    frame = pd.DataFrame([tuple(r) for r in rows], columns=["game_id", "feature_key", "value", "as_of"])
    frame["as_of"] = pd.to_datetime(frame["as_of"], utc=True).astype("datetime64[us, UTC]")
    latest = frame.groupby("game_id")["as_of"].transform("max")
    frame = frame[frame["as_of"] == latest]
    wide = frame.pivot(index="game_id", columns="feature_key", values="value").astype("float64")
    wide["as_of"] = frame.groupby("game_id")["as_of"].first()
    wide.columns.name = None
    return wide
