"""Sport adapters: how a (sport, entity) pair turns stored data into rows for the spec-driven engine.

Learner notes
-------------
* The engine in `src/lab/spec_backtest.py` knows nothing about NFL or NBA tables. An adapter loads one frame of
  labeled rows (one per game and entity) plus a feature frame in the same row order, and the engine does the
  walk-forward folds, fitting and scoring.
* Benchmark columns (`p_market`, `p_elo`, `market_line`) live in `rows`, never in `features`. A closing line is
  something a forecast made before kickoff does not have, so it must never be a model input (D-09).

Contract. `AdapterData.rows` has one row per (game, entity) with columns game_id, entity_id (empty string for
game targets), season, block (int), kickoff_utc (aware UTC), y (float) and optional p_market, p_elo,
market_line (a margin or a total, depending on the target). `AdapterData.features` has exactly the spec's
feature columns in the same row order. `coverage` is a plain dict; the engine reads `effective_first_test`,
`n_ties_excluded` from it when present.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Protocol

import pandas as pd
from sqlalchemy import bindparam, text

ROW_COLUMNS = ("game_id", "entity_id", "season", "block", "kickoff_utc", "y")
BENCHMARK_COLUMNS = ("p_market", "p_elo", "market_line")


@dataclass(frozen=True)
class AdapterData:
    rows: pd.DataFrame
    features: pd.DataFrame
    coverage: dict = field(default_factory=dict)


LIVE_ROW_COLUMNS = ("game_id", "entity_id", "kickoff_utc", "line_value", "line_source", "line_fetched_at", "ready")


@dataclass(frozen=True)
class LiveBatch:
    """Upcoming (game, entity) rows for the typed live writer (plan 15.1-24).

    `rows` has LIVE_ROW_COLUMNS: kickoff_utc and line_fetched_at are aware UTC (NaT when no line), `ready` says
    the writer's price rule passed and the game has not started. `features` has the spec's feature columns in the
    same row order, filled only for ready rows (NaN elsewhere). `dropped` counts ready rows that could not be
    scored because their features were missing (no rating fit, no history).
    """
    rows: pd.DataFrame
    features: pd.DataFrame
    dropped: int = 0


ReadyFn = Callable[[datetime, Optional[datetime]], bool]


class SportAdapter(Protocol):
    sport: str
    entity: str
    min_train_rows: int

    def load(self, db, spec, first_test: int, *, min_train_rows: int | None = None) -> AdapterData:
        ...

    # Optional (adapters that only train need not define it): upcoming rows and their as_of features for the
    # typed live writer. `skip` holds (game_id, entity_id) pairs that already have a prediction; `ready_fn(kickoff,
    # line_fetched_at)` is the writer's price rule. Features are built only for ready rows.
    def live_rows(self, db, spec, now: datetime, lead_minutes: int, *, skip=frozenset(),
                  ready_fn: Optional[ReadyFn] = None, lookback=None) -> LiveBatch:
        ...


_ADAPTERS: dict[tuple[str, str], Any] = {}


def register_adapter(adapter: SportAdapter) -> SportAdapter:
    """Register (or replace) the adapter for its (sport, entity) pair."""
    _ADAPTERS[(adapter.sport, adapter.entity)] = adapter
    return adapter


def get_adapter(sport: str, entity: str) -> SportAdapter:
    try:
        return _ADAPTERS[(sport, entity)]
    except (KeyError, TypeError):
        raise LookupError("no adapter for this sport and entity") from None


def empty_batch(feature_columns) -> LiveBatch:
    return LiveBatch(rows=pd.DataFrame({c: [] for c in LIVE_ROW_COLUMNS}),
                     features=pd.DataFrame({c: [] for c in feature_columns}))


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


_LINE_COLUMNS = {"home_margin": "spread", "total_points": "total"}
_LINE_SQL = {}
for _table, _kind in (("game_odds_history", "history"), ("game_odds", "current")):
    for _target, _col in _LINE_COLUMNS.items():
        _order = "ORDER BY game_id, fetched_at DESC, id DESC"
        _LINE_SQL[(_kind, _target)] = text(
            f"SELECT DISTINCT ON (game_id) game_id, {_col} AS value, source, fetched_at FROM {_table} "
            f"WHERE sport = :sport AND game_id IN :ids AND fetched_at <= :now AND {_col} IS NOT NULL "
            f"{_order}").bindparams(bindparam("ids", expanding=True))


def latest_market_line(db, sport: str, espn_ids, target: str, now: datetime) -> dict:
    """{espn id: (line value, source, fetched_at aware)}: the newest stored game line fetched at or before `now`.

    Margin is the negative of the stored home spread (so a favorite is a positive margin); total is the total.
    The newer of the current row and the newest history row wins, exactly like the binary writers' price rule.
    A line fetched after `now` is never used. Both columns are naive UTC.
    """
    ids = sorted({str(i) for i in espn_ids if i})
    if not ids or target not in _LINE_COLUMNS:
        return {}
    params = {"sport": sport, "ids": ids, "now": _aware(now).replace(tzinfo=None)}
    best: dict = {}
    for kind in ("history", "current"):
        for r in db.execute(_LINE_SQL[(kind, target)], params).fetchall():
            if r.fetched_at is None or r.value is None:
                continue
            fetched = _aware(r.fetched_at)
            value = -float(r.value) if target == "home_margin" else float(r.value)
            if r.game_id not in best or fetched > best[r.game_id][2]:
                best[r.game_id] = (value, r.source, fetched)
    return best
