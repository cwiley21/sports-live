"""Provider registry: one canonical key per provider, alias resolution and drop-in discovery.

Any immediate subpackage of src.providers that defines register() is discovered by
ensure_loaded(); register() calls register_provider (and add_route from capabilities).
"""
from __future__ import annotations

import importlib
import logging
import pkgutil
import re
from typing import Union

from src.providers.base import (
    ACCESS_CLASSES,
    BUDGET_KINDS,
    BUDGET_PERIODS,
    CAPABILITIES,
    OPERATIONS,
    SPORTS,
    ProviderSpec,
    ProviderState,
)

logger = logging.getLogger(__name__)

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")

_specs: dict[str, ProviderSpec] = {}
_aliases: dict[str, str] = {}
_loaded = False
_loading = False


def _validate(spec: ProviderSpec) -> None:
    if not _KEY_RE.match(spec.key or ""):
        raise ValueError(f"invalid provider key {spec.key!r}")
    if not set(spec.capabilities) <= CAPABILITIES:
        raise ValueError(f"{spec.key}: unknown capabilities {set(spec.capabilities) - CAPABILITIES}")
    if not set(spec.sports) <= set(SPORTS):
        raise ValueError(f"{spec.key}: unknown sports {set(spec.sports) - set(SPORTS)}")
    if spec.access_class not in ACCESS_CLASSES:
        raise ValueError(f"{spec.key}: invalid access_class {spec.access_class!r}")
    if spec.budget_kind is not None and spec.budget_kind not in BUDGET_KINDS:
        raise ValueError(f"{spec.key}: invalid budget_kind {spec.budget_kind!r}")
    if spec.budget_period is not None and spec.budget_period not in BUDGET_PERIODS:
        raise ValueError(f"{spec.key}: invalid budget_period {spec.budget_period!r}")
    for capability in spec.capabilities:
        method = OPERATIONS[capability]
        if not callable(getattr(spec.adapter, method, None)):
            raise ValueError(f"{spec.key}: advertises {capability} but adapter has no callable {method}")
        if spec.budget_kind is not None:
            cost = spec.request_costs.get(method)
            if isinstance(cost, bool) or not isinstance(cost, int) or cost <= 0:
                raise ValueError(f"{spec.key}: budgeted operation {method} needs a positive integer request cost")


def register_provider(spec: ProviderSpec) -> ProviderSpec:
    _validate(spec)
    if spec.key in _specs or spec.key in _aliases:
        raise ValueError(f"duplicate provider key {spec.key!r}")
    for alias in spec.aliases:
        if not _KEY_RE.match(alias):
            raise ValueError(f"invalid alias {alias!r}")
        if alias in _specs or alias in _aliases or alias == spec.key:
            raise ValueError(f"duplicate provider alias {alias!r}")
    if len(set(spec.aliases)) != len(spec.aliases):
        raise ValueError(f"{spec.key}: repeated alias")
    _specs[spec.key] = spec
    for alias in spec.aliases:
        _aliases[alias] = spec.key
    return spec


def canonical_key(name: str) -> str:
    """Resolve a key or alias to the canonical key (KeyError if unknown)."""
    ensure_loaded()
    return _canonical(name)


def _canonical(name: str) -> str:
    if name in _specs:
        return name
    if name in _aliases:
        return _aliases[name]
    raise KeyError(name)


def get_provider(name_or_alias: str) -> ProviderSpec:
    ensure_loaded()
    return _specs[_canonical(name_or_alias)]


def all_providers() -> list[ProviderSpec]:
    ensure_loaded()
    return list(_specs.values())


def provider_state(spec_or_key: Union[ProviderSpec, str]) -> ProviderState:
    """Settings are read at call time and never cached."""
    from src.config import settings

    spec = spec_or_key if isinstance(spec_or_key, ProviderSpec) else get_provider(spec_or_key)
    enabled = True if spec.enabled_setting is None else bool(getattr(settings, spec.enabled_setting, False))
    configured = all(bool(getattr(settings, name, None)) for name in spec.credential_settings)
    return ProviderState(enabled=enabled, configured=configured)


def ensure_loaded() -> None:
    """Import every immediate subpackage of src.providers and call its register() once.

    A package that fails to import or register is logged and skipped; discovery still completes
    once, so a retry cannot re-register the good packages and raise "duplicate key" (LO-01).
    """
    global _loaded, _loading
    if _loaded or _loading:
        return
    _loading = True
    try:
        import src.providers as pkg

        for info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda i: i.name):
            if not info.ispkg:
                continue
            try:
                module = importlib.import_module(f"{pkg.__name__}.{info.name}")
                register = getattr(module, "register", None)
                if register is None:
                    logger.debug("provider package %s defines no register(); skipped", info.name)
                    continue
                register()
            except Exception:
                logger.exception("provider package %s failed to register; skipped", info.name)
        _loaded = True
    finally:
        _loading = False


def snapshot_state() -> dict:
    return {"specs": dict(_specs), "aliases": dict(_aliases), "loaded": _loaded}


def restore_state(state: dict) -> None:
    global _loaded
    _specs.clear()
    _specs.update(state["specs"])
    _aliases.clear()
    _aliases.update(state["aliases"])
    _loaded = state["loaded"]
