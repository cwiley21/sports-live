"""Job handler registry and the per-run JobContext.

Handlers register by job_type (optionally pinned to a provider). The runner is not
provider-specific. Handlers never commit: apply() runs inside the runner's transaction.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Optional, Protocol, runtime_checkable


class BudgetRefused(Exception):
    """A budget refusal is not a failure: the job is deferred, no attempt is consumed."""

    def __init__(self, retry_after_seconds: int = 60, message: str = "budget refused"):
        super().__init__(message)
        self.retry_after_seconds = int(retry_after_seconds)


class LeaseLost(Exception):
    """This worker no longer owns the job; abort quietly without writing anything."""


@dataclass
class FetchedUnit:
    payload: Any
    next_cursor: dict
    done: bool = False


@dataclass
class JobContext:
    job_id: int
    provider: Optional[str]
    job_type: str
    partition_key: str
    cursor: dict
    attempts: int
    now: Callable[[], datetime]
    owner: str
    resolver: Optional[Callable[[str, int], Awaitable[None]]] = field(default=None, repr=False)
    heartbeat_fn: Optional[Callable[[], Awaitable[None]]] = field(default=None, repr=False)

    async def reserve_budget(self, cost: int) -> None:
        """Raises BudgetRefused. With no resolver, a budgeted provider fails closed."""
        if self.resolver is not None:
            await self.resolver(self.provider, cost)
            return
        if self.provider is None:
            return
        try:
            from src.providers import registry as provider_registry
            spec = provider_registry.get_provider(self.provider)
        except KeyError:
            return  # unknown provider: synthetic unbudgeted runner tests only
        if spec.budget_kind is not None:
            raise RuntimeError(f"{spec.key} is budgeted and no budget resolver was supplied")

    async def heartbeat(self) -> None:
        """Extend the lease; raises LeaseLost when this worker no longer owns it."""
        if self.heartbeat_fn is not None:
            await self.heartbeat_fn()

    async def fetch_provider(self, operation: str, **inputs) -> Any:
        from src.providers import capabilities
        from src.providers import registry as provider_registry

        canonical = provider_registry.get_provider(self.provider).key

        async def bridge(provider: str, cost: int) -> None:
            if provider_registry.get_provider(provider).key != canonical:
                raise RuntimeError("budget reservation for a different provider")
            await self.reserve_budget(cost)

        return await capabilities.execute_operation(self.provider, operation,
                                                    reserve_budget=bridge, **inputs)


@runtime_checkable
class JobHandler(Protocol):
    job_type: str
    provider: Optional[str]

    async def fetch(self, ctx: JobContext) -> Optional[FetchedUnit]: ...

    def apply(self, ctx: JobContext, db, unit: FetchedUnit) -> None: ...


_HANDLERS: dict = {}


def register_handler(handler) -> None:
    key = (getattr(handler, "provider", None), handler.job_type)
    if key in _HANDLERS:
        raise ValueError(f"handler already registered for {key}")
    _HANDLERS[key] = handler


def get_handler(provider: Optional[str], job_type: str):
    return _HANDLERS.get((provider, job_type)) or _HANDLERS.get((None, job_type))


def registered_job_types() -> list:
    return list(_HANDLERS.keys())


def snapshot_state() -> dict:
    return dict(_HANDLERS)


def restore_state(state: dict) -> None:
    _HANDLERS.clear()
    _HANDLERS.update(state)
