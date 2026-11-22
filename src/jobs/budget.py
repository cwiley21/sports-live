"""Per-provider budgets (DATA-04).

One interface, two implementations chosen by ProviderSpec.budget_kind:

* provider_reported: READ-ONLY. Usage is whatever the provider last reported, supplied by a
  registered usage reader (an in-memory or persisted value; a reader MUST NOT perform network
  I/O). No counter of any kind is kept.
* persisted_counter: a provider_budget_ledger row. Reservation is one atomic conditional UPDATE
  in its own short transaction BEFORE the fetch, so a crash can over-count but never under-count.

Q2: Phase 11 does not change Phase 10's cap or its check; this class only READS provider-reported
usage and keeps no counter. src.data.live_quotes and src.data.odds are not modified.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Optional

from sqlalchemy import DateTime, bindparam, text

from src.config import settings
from src.jobs.registry import BudgetRefused

logger = logging.getLogger(__name__)

_DEFAULT_RETRY_SECONDS = 300


@dataclass(frozen=True)
class BudgetStatus:
    used: Optional[int]
    cap: Optional[int]
    reported: bool

    def to_dict(self) -> dict:
        return {"used": self.used, "cap": self.cap, "reported": self.reported}


def _utcnow() -> datetime:
    return datetime.utcnow()


def _setting_cap(name: Optional[str]) -> Optional[int]:
    """Cap read from settings at call time (never cached)."""
    if not name:
        return None
    value = getattr(settings, name, None)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _period_key(period: str, now: datetime) -> str:
    return now.strftime("%Y-%m") if period == "month" else now.strftime("%Y-%m-%d")


def _period_end(period: str, now: datetime) -> datetime:
    if period == "month":
        year, month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
        return datetime(year, month, 1)
    return datetime(now.year, now.month, now.day) + timedelta(days=1)


def _seconds_to_period_end(period: str, now: datetime) -> int:
    return max(int((_period_end(period, now) - now).total_seconds()), 1)


def _check_cost(cost) -> None:
    if isinstance(cost, bool) or not isinstance(cost, int) or cost <= 0:
        raise ValueError(f"budget cost must be a positive integer, got {cost!r}")


class PersistedCounterBudget:
    """Ledger-backed budget for providers that report no usage themselves."""

    def __init__(self, provider: str, cap_getter: Callable[[], Optional[int]], period: str,
                 purpose: str = "jobs"):
        if period not in ("month", "day"):
            raise ValueError(f"unsupported budget period {period!r}")
        self.provider = provider
        self._cap_getter = cap_getter
        self.period = period
        self.purpose = purpose

    def cap(self) -> Optional[int]:
        return self._cap_getter()

    async def reserve(self, session_factory, cost: int, now: Optional[datetime] = None) -> None:
        _check_cost(cost)
        now = now or _utcnow()
        cap = self.cap()
        retry = _seconds_to_period_end(self.period, now)
        if cap is None or cap <= 0:
            raise BudgetRefused(retry_after_seconds=_DEFAULT_RETRY_SECONDS,
                                message=f"{self.provider} budget cap is zero or unset")
        key = _period_key(self.period, now)
        params = {"p": self.provider, "k": key, "u": self.purpose, "cost": cost, "cap": cap, "now": now}
        insert = text(
            "INSERT INTO provider_budget_ledger (provider, period_key, purpose, units_used, updated_at) "
            "VALUES (:p, :k, :u, 0, :now) ON CONFLICT (provider, period_key, purpose) DO NOTHING"
        ).bindparams(bindparam("now", type_=DateTime))
        update = text(
            "UPDATE provider_budget_ledger SET units_used = units_used + :cost, updated_at = :now "
            "WHERE provider = :p AND period_key = :k AND purpose = :u AND units_used + :cost <= :cap"
        ).bindparams(bindparam("now", type_=DateTime))
        # Own short transaction, committed before the fetch (fail closed: a later job failure
        # does not give the units back).
        with session_factory() as db:
            db.execute(insert, params)
            # UPDATE locks the row; under READ COMMITTED a waiting loser rechecks WHERE.
            # rowcount tells us whether this reservation stayed within the budget.
            result = db.execute(update, params)
            granted = result.rowcount == 1
            db.commit()
        if not granted:
            raise BudgetRefused(retry_after_seconds=retry,
                                message=f"{self.provider} budget exhausted for {key}")

    def status(self, db, now: Optional[datetime] = None) -> BudgetStatus:
        now = now or _utcnow()
        used = db.execute(
            text("SELECT COALESCE(SUM(units_used), 0) FROM provider_budget_ledger "
                 "WHERE provider = :p AND period_key = :k"),
            {"p": self.provider, "k": _period_key(self.period, now)},
        ).scalar()
        return BudgetStatus(used=int(used or 0), cap=self.cap(), reported=False)


def _no_usage() -> Optional[int]:
    # 11-BASELINE fact 2: live_quotes keeps no module-level usage value (it parses the header
    # locally and discards it), so there is nothing to read without a network call.
    return None


# provider canonical key -> usage reader (reads a stored value only; never performs network I/O)
_USAGE_READERS: dict = {"odds_api": _no_usage}


def register_usage_reader(provider_key: str, fn: Callable[[], Optional[int]]) -> None:
    from src.providers import registry
    try:
        provider_key = registry.canonical_key(provider_key)
    except KeyError:
        pass
    _USAGE_READERS[provider_key] = fn


class ProviderReportedBudget:
    """Read-only budget: usage is whatever the provider reported. Keeps no counter."""

    def __init__(self, provider: str, cap_getter: Callable[[], Optional[int]], period: str = "month"):
        self.provider = provider
        self._cap_getter = cap_getter
        self.period = period

    def cap(self) -> Optional[int]:
        return self._cap_getter()

    def usage(self) -> Optional[int]:
        reader = _USAGE_READERS.get(self.provider, _no_usage)
        try:
            value = reader()
        except Exception:
            logger.warning("usage reader for %s raised", self.provider)
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        return value

    async def reserve(self, session_factory, cost: int, now: Optional[datetime] = None) -> None:
        _check_cost(cost)
        now = now or _utcnow()
        cap = self.cap()
        if cap is None or cap <= 0:
            raise BudgetRefused(retry_after_seconds=_DEFAULT_RETRY_SECONDS,
                                message=f"{self.provider} budget cap is zero or unset")
        used = self.usage()
        if used is None:
            raise BudgetRefused(retry_after_seconds=_DEFAULT_RETRY_SECONDS,
                                message=f"{self.provider} usage is not reported")
        if used + cost > cap:
            raise BudgetRefused(retry_after_seconds=_seconds_to_period_end(self.period, now),
                                message=f"{self.provider} credits exhausted")

    def status(self, db=None, now: Optional[datetime] = None) -> BudgetStatus:
        used = self.usage()
        return BudgetStatus(used=used, cap=self.cap(), reported=used is not None)


def budget_for_provider(provider_or_alias: str):
    """The provider's Budget, or None when its spec declares no budget_kind (or it is unknown)."""
    from src.providers import registry
    try:
        spec = registry.get_provider(provider_or_alias)
    except KeyError:
        return None
    if spec.budget_kind is None:
        return None
    period = spec.budget_period or "month"
    name = spec.budget_cap_setting

    def cap_getter() -> Optional[int]:
        return _setting_cap(name)

    if spec.budget_kind == "provider_reported":
        return ProviderReportedBudget(spec.key, cap_getter, period)
    return PersistedCounterBudget(spec.key, cap_getter, period)


def budget_status(db, provider_or_alias: str, now: Optional[datetime] = None) -> Optional[BudgetStatus]:
    """None means no budget configured. Never performs network I/O."""
    budget = budget_for_provider(provider_or_alias)
    return None if budget is None else budget.status(db, now)


def make_budget_resolver(session_factory, now_fn: Callable[[], datetime] = _utcnow):
    """Async (provider, cost) -> None for the runner; raises BudgetRefused, no-op without a budget."""

    async def resolver(provider: str, cost: int) -> None:
        budget = budget_for_provider(provider)
        if budget is None:
            return None
        await budget.reserve(session_factory, cost, now_fn())
        return None

    return resolver


def snapshot_state() -> dict:
    return dict(_USAGE_READERS)


def restore_state(state: dict) -> None:
    _USAGE_READERS.clear()
    _USAGE_READERS.update(state)
