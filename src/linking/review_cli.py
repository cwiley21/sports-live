"""Review quarantined provider id links from the command line.

    python -m src.linking.review_cli list [--entity-type player|team|game] [--limit N]
    python -m src.linking.review_cli confirm LINK_ID --key espn:123
    python -m src.linking.review_cli reject LINK_ID

Production has no admin sign-in, so this is the review path there. It uses SessionLocal, so it
acts on whatever DATABASE_URL the operator sets. Writes to the production database are
owner-gated by policy; the operator already holds the credentials, so the CLI adds no privilege.
Service functions never commit: this module commits after a success and rolls back on failure.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from sqlalchemy import select

from src.core.resilience import redact_secrets
from src.linking import service
from src.models import ProviderIdLink, ProviderLinkEvent

KEY_RE = re.compile(r"^espn:\d+$")
MAX_KEY_LEN = 80


def _key(value: str) -> str:
    if len(value) > MAX_KEY_LEN or not KEY_RE.match(value):
        raise argparse.ArgumentTypeError("key must look like espn:<digits>")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m src.linking.review_cli")
    sub = parser.add_subparsers(dest="command", required=True)
    lst = sub.add_parser("list", help="list quarantined links")
    lst.add_argument("--entity-type", choices=("player", "team", "game"))
    lst.add_argument("--limit", type=int, default=50)
    conf = sub.add_parser("confirm", help="confirm a quarantined link against one of its candidates")
    conf.add_argument("link_id", type=int)
    conf.add_argument("--key", required=True, type=_key)
    rej = sub.add_parser("reject", help="reject a quarantined link")
    rej.add_argument("link_id", type=int)
    return parser


def _candidate_keys(link: ProviderIdLink) -> list[str]:
    try:
        items = json.loads(link.candidates_json) if link.candidates_json else []
    except ValueError:
        return []
    return [str(c.get("internal_key")) for c in items if c.get("internal_key")]


def _list(db, args) -> int:
    stmt = select(ProviderIdLink).where(ProviderIdLink.status == "quarantined")
    if args.entity_type:
        stmt = stmt.where(ProviderIdLink.entity_type == args.entity_type)
    stmt = stmt.order_by(ProviderIdLink.created_at, ProviderIdLink.id).limit(max(args.limit, 0))
    for link in db.execute(stmt).scalars():
        ev = db.execute(
            select(ProviderLinkEvent.detail_json).where(
                ProviderLinkEvent.link_id == link.id, ProviderLinkEvent.event.in_(("quarantined", "auto_link_invalidated"))
            ).order_by(ProviderLinkEvent.id.desc()).limit(1)
        ).scalar_one_or_none()
        try:
            reason = (json.loads(ev) or {}).get("reason") if ev else None
        except ValueError:
            reason = None
        print(f"{link.id}\t{link.provider}\t{link.sport}\t{link.entity_type}\t{link.provider_key}"
              f"\t{reason or '-'}\t{','.join(_candidate_keys(link)) or '-'}")
    return 0


def main(argv=None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    from src.core.database import SessionLocal

    with SessionLocal() as db:
        try:
            if args.command == "list":
                return _list(db, args)
            if args.command == "confirm":
                service.confirm_link(db, args.link_id, args.key, actor_user_id=None)
                db.commit()
                print(f"confirmed {args.link_id} -> {args.key}")
            else:
                service.reject_link(db, args.link_id, actor_user_id=None)
                db.commit()
                print(f"rejected {args.link_id}")
            return 0
        except service.TargetOccupied as exc:
            db.commit()  # the service flushed a target_occupied audit event after its savepoint
            print(redact_secrets(f"error: target_occupied {exc}"), file=sys.stderr)
            return 1
        except service.LinkError as exc:
            db.rollback()
            print(redact_secrets(f"error: {type(exc).__name__}: {exc}"), file=sys.stderr)
            return 1
        except Exception:
            db.rollback()
            raise


if __name__ == "__main__":
    sys.exit(main())
