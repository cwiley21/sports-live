"""Discovery of Phase 11 process-wide registries for test isolation."""
import importlib
import importlib.util

REGISTRY_MODULES = (
    "src.providers.registry",
    "src.providers.capabilities",
    "src.analytics.registry",
    "src.jobs.registry",
    "src.jobs.budget",
)


def _is_missing_target(exc: ModuleNotFoundError, name: str) -> bool:
    """True only when the missing module is the target itself or one of its dotted parents."""
    missing = exc.name or ""
    return name == missing or name.startswith(missing + ".")


def import_registry(name: str):
    """Return the module, or None if it (or a dotted parent) does not exist yet.

    Unrelated import failures (a registry that exists but imports something broken) re-raise.
    """
    try:
        if importlib.util.find_spec(name) is None:
            return None
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name and _is_missing_target(exc, name):
            return None
        raise


def snapshot_registries(names=REGISTRY_MODULES):
    """[(module, state)] for every present registry exposing snapshot_state and restore_state."""
    saved = []
    for name in names:
        mod = import_registry(name)
        if mod is not None and hasattr(mod, "snapshot_state") and hasattr(mod, "restore_state"):
            saved.append((mod, mod.snapshot_state()))
    return saved


def restore_registries(saved) -> None:
    for mod, state in saved:
        mod.restore_state(state)
