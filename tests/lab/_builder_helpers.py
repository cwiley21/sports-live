"""Builders for the analyst-run freeze and builder-version tests (plan 15.1-21)."""
from __future__ import annotations

from src.lab import spec_backtest
from src.lab.spec import validate_spec
from src.models import LabRun

NFL_RAW = {"sport": "nfl", "target": "home_win", "variant": "performance", "features": ["elo_diff", "rest_diff"],
           "first_test_season": 2024, "model_type": "logistic"}


def done_spec_run(db, raw=None, *, created_by: str = "user:1", min_train_rows: int = 4) -> int:
    """A finished analyst backtest run (with its stored artifact) on the seeded league."""
    spec = validate_spec(raw or NFL_RAW)
    row = LabRun(kind="backtest", model_key=spec.model_key, spec_json=spec.canonical_dict(),
                 spec_hash=spec.spec_hash, status="queued", created_by=created_by)
    db.add(row)
    db.commit()
    rid = spec_backtest.run_spec_backtest(db, int(row.id), min_train_rows=min_train_rows)
    db.expire_all()
    return int(rid)
