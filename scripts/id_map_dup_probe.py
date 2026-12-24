"""READ-ONLY probe: duplicate decided game/team links per provider and ESPN key.

Run against production BEFORE `alembic upgrade head` applies p31_id_map (owner action).
Exit 0 = no duplicates (safe to migrate), 1 = duplicates found. SELECT only; never writes.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select

from src.models import ProviderIdLink

DECIDED = ("auto", "confirmed", "created")


def find_duplicate_decided_links(db) -> list:
    stmt = (
        select(ProviderIdLink.provider, ProviderIdLink.sport, ProviderIdLink.entity_type,
               ProviderIdLink.internal_key, func.count().label("n"))
        .where(ProviderIdLink.entity_type.in_(("game", "team")),
               ProviderIdLink.internal_key.is_not(None),
               ProviderIdLink.status.in_(DECIDED))
        .group_by(ProviderIdLink.provider, ProviderIdLink.sport, ProviderIdLink.entity_type,
                  ProviderIdLink.internal_key)
        .having(func.count() > 1)
        .order_by(ProviderIdLink.provider, ProviderIdLink.internal_key)
    )
    return [tuple(r) for r in db.execute(stmt).all()]


def main() -> int:
    from src.core.database import SessionLocal

    with SessionLocal() as db:
        rows = find_duplicate_decided_links(db)
    for provider, sport, entity_type, key, n in rows:
        print(f"DUPLICATE provider={provider} sport={sport} type={entity_type} key={key} count={n}")
    print(f"{len(rows)} duplicate group(s)")
    return 1 if rows else 0


if __name__ == "__main__":
    sys.exit(main())
