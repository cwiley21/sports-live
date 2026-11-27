"""Break-glass admin CLI (server access, no web session).

    uv run python -m src.admin grant-role someone@example.com admin
    uv run python -m src.admin revoke-role someone@example.com admin
    uv run python -m src.admin list-admins
    uv run python -m src.admin purge-sportradar --yes

Exit codes: 0 success, 1 purge failure, 2 unknown user / invalid role / bad DB location /
purge without --yes / purge while SPORTRADAR_ENABLED is on (without --force), 3 last-admin refusal.
"""
from __future__ import annotations

import argparse
import sys
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from src.core import roles
from src.core.db_engine import create_db_engine
from src.core.migrations import SchemaNotAtHead, assert_schema_at_head
from src.models import User

SOURCE = "cli"


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m src.admin", description="Role administration.")
    p.add_argument("--db-url", default=None, help="PostgreSQL URL; default: DATABASE_URL from settings")
    p.add_argument("--allow-onedrive", action="store_true")
    p.add_argument("--allow-local-test-db", action="store_true",
                   help="lab commands: allow a local host only for an nfl_live_test_* database (tests)")
    sub = p.add_subparsers(dest="command", required=True)
    from src.admin.lab_cli import register_lab_commands
    register_lab_commands(sub)
    for name in ("grant-role", "revoke-role"):
        sp = sub.add_parser(name, help=f"{name.split('-')[0]} a role")
        sp.add_argument("user", help="exact email or username")
        sp.add_argument("role", help="admin or analyst")
    sub.add_parser("list-admins", help="list active admins")
    sp = sub.add_parser("purge-sportradar", help="delete all Sportradar data (cannot be undone)")
    sp.add_argument("--yes", action="store_true", help="confirm the destructive purge")
    sp.add_argument("--force", action="store_true",
                    help="purge even while SPORTRADAR_ENABLED is on (the next daily check re-imports)")
    return p


def _find_user(db, ident: str) -> Optional[User]:
    ident = (ident or "").strip()
    user = db.query(User).filter(User.email == ident.lower()).first()
    if user is None:
        user = db.query(User).filter(User.username == ident).first()
    return user


PURGE_WARNING = (
    "Purge all Sportradar data from the server shell. This cannot be undone."
)


PURGE_ENABLED_REFUSAL = (
    "ERROR: Sportradar is still enabled, so the next daily check would import the data again. "
    "Set SPORTRADAR_ENABLED=false and remove SPORTRADAR_API_KEY first, restart the app, then "
    "re-run. Use --force to purge anyway."
)


def _purge_sportradar(db, confirmed: bool, force: bool = False) -> int:
    if not confirmed:
        print(f"{PURGE_WARNING} Re-run with --yes to confirm.", file=sys.stderr)
        return 2
    from src.config.settings import settings
    if settings.sportradar_enabled and not force:
        # The flag alone is enough to refuse: only its truthiness is read, never the key.
        print(PURGE_ENABLED_REFUSAL, file=sys.stderr)
        return 2
    print(PURGE_WARNING)
    from src.core.resilience import redact_secrets
    from src.sportradar.purge import purge_sportradar_data
    try:
        counts = purge_sportradar_data(db)
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"ERROR: purge failed: {redact_secrets(str(exc))[:200]}", file=sys.stderr)
        return 1
    print(f"OK: purged {counts['analytics_values']} sportradar values")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.db_url:
        url = args.db_url
    else:
        from src.config.settings import settings
        url = settings.database_url
    try:
        from src.ingest.backfill import DbLocationError, check_db_location
        check_db_location(url, args.allow_onedrive)
    except ImportError:  # guard unavailable: skip it
        pass
    except Exception as exc:
        if type(exc).__name__ != "DbLocationError":
            raise
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    try:
        engine = create_db_engine(url)
    except ValueError:
        print("ERROR: --db-url must be a PostgreSQL URL.", file=sys.stderr)
        return 2
    try:
        assert_schema_at_head(engine)
    except SchemaNotAtHead as exc:
        engine.dispose()
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        from src.admin.lab_cli import LAB_COMMANDS, run_lab_command
        if args.command in LAB_COMMANDS:
            return run_lab_command(args, db, url)
        if args.command == "list-admins":
            rows = db.execute(text(
                "SELECT u.id, u.username, u.email FROM user_roles ur JOIN users u ON u.id = ur.user_id "
                "WHERE ur.role = 'admin' AND ur.revoked_at IS NULL AND u.is_active IS NOT FALSE "
                "ORDER BY u.id"
            )).fetchall()
            for r in rows:
                print(f"{r[0]}\t{r[1]}\t{r[2]}")
            return 0
        if args.command == "purge-sportradar":
            return _purge_sportradar(db, args.yes, args.force)
        user = _find_user(db, args.user)
        if user is None:
            print(f"ERROR: unknown user {args.user!r}", file=sys.stderr)
            return 2
        action = roles.grant_role if args.command == "grant-role" else roles.revoke_role
        try:
            action(db, target_user_id=user.id, role=args.role, actor_user_id=None, source=SOURCE)
        except roles.RoleError as exc:
            print(f"ERROR: {exc.code}", file=sys.stderr)
            return 3 if exc.code == "last_admin" else 2
        print(f"OK: {args.command} {args.role} {user.username}")
        return 0
    finally:
        db.close()
        engine.dispose()
