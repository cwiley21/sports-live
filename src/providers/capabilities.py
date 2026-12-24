"""Static ordered capability route table and dispatch.

Routes are keyed by (sport, capability). routes_for returns only providers that are enabled AND
configured, in table order. Settlement never uses this module (D-07).
"""
from __future__ import annotations

import logging
import re
from typing import Any, Awaitable, Callable, Optional, Union

from src.core.resilience import redact_secrets
from src.providers import registry
from src.providers.base import (
    CAPABILITIES,
    OPERATIONS,
    SPORTS,
    BudgetedRequestContext,
    CapabilityUnavailable,
    NoopRequestContext,
    ProviderSpec,
    ProviderTransientError,
)

logger = logging.getLogger(__name__)

_ROUTES: dict[tuple[str, str], list[str]] = {}
_CAPABILITY_OF = {method: capability for capability, method in OPERATIONS.items()}
_SECRET_RE = re.compile(r"(?i)((?:api[_-]?key|token|key|secret|password)=)[^&\s'\"]+")
_CAUSE_MAX = 200


def _check(sport: str, capability: str) -> None:
    if sport not in SPORTS:
        raise ValueError(f"unknown sport {sport!r}")
    if capability not in CAPABILITIES:
        raise ValueError(f"unknown capability {capability!r}")


def add_route(sport: str, capability: str, provider_key: str, *, position: Optional[int] = None) -> None:
    _check(sport, capability)
    if provider_key not in registry._specs:
        raise KeyError(provider_key)
    keys = _ROUTES.setdefault((sport, capability), [])
    if provider_key in keys:
        return
    if position is None:
        keys.append(provider_key)
    else:
        keys.insert(position, provider_key)


def route_keys(sport: str, capability: str) -> tuple:
    _check(sport, capability)
    registry.ensure_loaded()
    return tuple(_ROUTES.get((sport, capability), ()))


def routes_for(sport: str, capability: str) -> list[ProviderSpec]:
    """Enabled and configured providers for (sport, capability), in table order."""
    out = []
    for key in route_keys(sport, capability):
        spec = registry.get_provider(key)
        state = registry.provider_state(spec)
        if state.enabled and state.configured:
            out.append(spec)
    return out


def _redact(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return redact_secrets(_SECRET_RE.sub(r"\1***", text))[:_CAUSE_MAX]


async def execute_operation(
    provider_or_spec: Union[ProviderSpec, str],
    operation: str,
    *,
    reserve_budget: Optional[Callable[[str, int], Awaitable[None]]] = None,
    **inputs,
):
    """Validate sport/capability/port/state, build the request context, invoke the bound port."""
    capability = _CAPABILITY_OF.get(operation)
    if capability is None:
        raise ValueError(f"unknown operation {operation!r}")
    spec = provider_or_spec if isinstance(provider_or_spec, ProviderSpec) else registry.get_provider(provider_or_spec)
    sport = inputs.get("sport")
    if sport not in spec.sports:
        raise ValueError(f"{spec.key} does not serve sport {sport!r}")
    if capability not in spec.capabilities:
        raise ValueError(f"{spec.key} does not advertise {capability}")
    port = getattr(spec.adapter, operation, None)
    if not callable(port):
        raise ValueError(f"{spec.key} has no callable {operation}")
    state = registry.provider_state(spec)
    if not (state.enabled and state.configured):
        raise CapabilityUnavailable(f"{spec.key} is disabled or unconfigured")
    if spec.budget_kind is not None:
        cost = spec.request_costs.get(operation)
        if isinstance(cost, bool) or not isinstance(cost, int) or cost <= 0:
            raise ValueError(f"{spec.key}: no positive request cost declared for {operation}")
        if reserve_budget is None:
            raise ValueError(f"{spec.key} is budgeted and no reserve_budget resolver was supplied")
        context = BudgetedRequestContext(spec.key, reserve_budget, cost)
    else:
        context = NoopRequestContext()
    return await port(request_context=context, **inputs)


async def execute_capability_tagged(sport: str, capability: str, *, reserve_budget=None,
                                    skip_unresolvable_budgeted: bool = False,
                                    **inputs) -> tuple[str, Any]:
    """Walk routes_for in order; fall back only on ProviderTransientError. Returns (provider_key, value).

    BudgetRefused (raised by the injected resolver) and data-shape errors propagate. A budgeted
    route with no resolver fails closed (ValueError) unless `skip_unresolvable_budgeted` is set, in
    which case it is skipped with a recorded cause (the live gateway's display-only chain).
    """
    _check(sport, capability)
    operation = OPERATIONS[capability]
    causes = []
    for spec in routes_for(sport, capability):
        if skip_unresolvable_budgeted and spec.budget_kind is not None and reserve_budget is None:
            # A budgeted route cannot run without a resolver (execute_operation fails closed with
            # ValueError). Skip it so the rest of the chain and the caller's stale tier still run.
            logger.warning("provider %s skipped for %s/%s: budgeted, no reserve_budget resolver",
                           spec.key, sport, capability)
            causes.append(f"{spec.key}: skipped (budgeted, no reserve_budget resolver)")
            continue
        try:
            value = await execute_operation(spec, operation, reserve_budget=reserve_budget, sport=sport, **inputs)
            return spec.key, value
        except ProviderTransientError as exc:
            logger.warning("provider %s transient failure for %s/%s", spec.key, sport, capability)
            causes.append(f"{spec.key}: {_redact(exc)}")
    raise CapabilityUnavailable(f"no provider available for {sport}/{capability}", tuple(causes))


async def execute_capability(sport: str, capability: str, *, reserve_budget=None, **inputs):
    """Same dispatch as execute_capability_tagged, returning only the value."""
    return (await execute_capability_tagged(sport, capability, reserve_budget=reserve_budget, **inputs))[1]


def snapshot_state() -> dict:
    return {key: list(value) for key, value in _ROUTES.items()}


def restore_state(state: dict) -> None:
    _ROUTES.clear()
    _ROUTES.update({key: list(value) for key, value in state.items()})
