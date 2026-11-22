"""Viewer roles and source visibility for analytics reads (D-09, ruling 18)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from src.analytics import registry as analytics_registry
from src.core.roles import effective_roles
from src.providers import registry as provider_registry

PRIVILEGED_ROLES = frozenset({"analyst", "admin"})


def viewer_roles(db: Session, user) -> frozenset:
    """Roles held by the viewer; empty for an anonymous or inactive viewer."""
    if user is None:
        return frozenset()
    return frozenset(effective_roles(db, user))


def can_see_restricted(roles) -> bool:
    return bool(PRIVILEGED_ROLES & set(roles or ()))


def source_access_class(source_key: str) -> str:
    """'public' or 'restricted'. Derived sources are public; any other unknown key is
    restricted, so a provider whose package is missing or failed to load fails closed (LO-05)."""
    try:
        return provider_registry.get_provider(source_key).access_class
    except KeyError:
        if source_key in analytics_registry.DERIVED_SOURCE_LABELS:
            return "public"
        return "restricted"


def source_label(source_key: str) -> str:
    try:
        return provider_registry.get_provider(source_key).label
    except KeyError:
        return analytics_registry.DERIVED_SOURCE_LABELS.get(source_key, source_key)
