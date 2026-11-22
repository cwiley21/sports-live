"""Typed internal keys ('espn:<id>' | 'canon:<id>') and the one resolver consumers use.

Read-only. Every lookup is scoped by sport and entity type; provider ids never become ESPN ids.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.models import ProviderIdLink

KINDS = ("espn", "canon")
DECIDED_STATUSES = ("auto", "confirmed", "created")


@dataclass(frozen=True)
class InternalRef:
    kind: str  # "espn" | "canon"
    id: str
    key: str


def espn_key(id) -> str:
    return f"espn:{id}"


def canon_key(id) -> str:
    return f"canon:{id}"


def parse_internal_key(key) -> tuple[str, str]:
    """('espn', '123') for 'espn:123'; ValueError for any other shape."""
    if not isinstance(key, str):
        raise ValueError(f"internal key must be a string, got {type(key).__name__}")
    parts = key.split(":")
    if len(parts) != 2 or parts[0] not in KINDS or not parts[1].strip():
        raise ValueError(f"malformed internal key: {key!r}")
    return parts[0], parts[1]


def resolve_internal(db: Session, provider: str, sport: str, entity_type: str,
                     provider_key) -> Optional[InternalRef]:
    """Internal reference for a provider key, or None.

    ESPN keys resolve to themselves without a link row. Other providers resolve only through a
    link whose status is auto, confirmed or created and that has a non-null internal_key;
    quarantined and rejected links never resolve.
    """
    if provider == "espn":
        return InternalRef("espn", str(provider_key), espn_key(provider_key))
    link = db.execute(
        select(ProviderIdLink).where(
            ProviderIdLink.provider == provider,
            ProviderIdLink.sport == sport,
            ProviderIdLink.entity_type == entity_type,
            ProviderIdLink.provider_key == str(provider_key),
            ProviderIdLink.status.in_(DECIDED_STATUSES),
            ProviderIdLink.internal_key.is_not(None),
        )
    ).scalar_one_or_none()
    if link is None:
        return None
    try:
        kind, ident = parse_internal_key(link.internal_key)
    except ValueError:
        return None
    return InternalRef(kind, ident, link.internal_key)
