"""Admin API package: one guarded router; sub-modules are discovered from a fixed tuple.

Plans 11-20 and 11-21 add modules (roles, providers, links, mismatches) that each expose
`router`; this file and main.py are not edited again.
"""
import importlib

from fastapi import APIRouter

from src.api.admin.deps import ADMIN_DEPENDENCIES

router = APIRouter(prefix="/admin", dependencies=ADMIN_DEPENDENCIES, tags=["admin"])

ADMIN_SUBROUTERS = ("roles", "providers", "links", "mismatches")


def _include_subrouters() -> None:
    for name in ADMIN_SUBROUTERS:
        path = "src.api.admin." + name
        try:
            module = importlib.import_module(path)
        except ModuleNotFoundError as exc:
            if exc.name == path:
                continue  # not written yet
            raise
        router.include_router(module.router)


_include_subrouters()
