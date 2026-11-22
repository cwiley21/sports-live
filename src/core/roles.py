"""Role store service (D-04): admin and analyst roles read from the DB on every request.

Roles are never placed in the JWT. admin implies analyst. Admin revocations serialize
before the guarded UPDATE so two READ COMMITTED transactions cannot remove both admins.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, List, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy import DateTime, bindparam, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.config import settings
from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.models import RoleAudit, User, UserRole

logger = logging.getLogger(__name__)

ROLES = ("admin", "analyst")


class RoleError(Exception):
    """code in {"invalid_role", "not_found", "inactive_user", "last_admin"}."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def _now(now: Optional[datetime] = None) -> datetime:
    return now or datetime.utcnow()


def _is_dev(user) -> bool:
    return getattr(user, "oauth_provider", None) == "dev"


def _is_active(user) -> bool:
    return user is not None and user.is_active is not False


def effective_roles(db: Session, user) -> List[str]:
    if not _is_active(user):
        return []
    if _is_dev(user):
        return list(ROLES) if settings.dev_bypass_enabled else []
    rows = (
        db.query(UserRole.role)
        .filter(UserRole.user_id == user.id, UserRole.revoked_at.is_(None))
        .all()
    )
    held = {r[0] for r in rows}
    if "admin" in held:
        held.add("analyst")
    return [r for r in ROLES if r in held]


def has_role(db: Session, user, role: str) -> bool:
    return role in effective_roles(db, user)


def require_role(role: str) -> Callable:
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")

    def dependency(request: Request, db: Session = Depends(get_db)):
        user = resolve_request_user(db, request)  # 401 when anonymous
        if not has_role(db, user, role):
            raise HTTPException(status_code=403, detail="forbidden")
        return user

    return dependency


def _audit(db: Session, *, user_id, role, action, source, actor_user_id, at) -> None:
    db.add(RoleAudit(user_id=user_id, role=role, action=action, source=source,
                     actor_user_id=actor_user_id, at=at))


def grant_role(db: Session, *, target_user_id: int, role: str, actor_user_id: Optional[int],
               source: str) -> UserRole:
    if role not in ROLES:
        raise RoleError("invalid_role")
    target = db.get(User, target_user_id)
    if target is None:
        raise RoleError("not_found")
    if not _is_active(target):
        raise RoleError("inactive_user")
    now = _now()
    row = db.query(UserRole).filter_by(user_id=target_user_id, role=role).first()
    if row is not None and row.revoked_at is None:
        return row  # already held: no-op, no audit
    try:
        if row is None:
            row = UserRole(user_id=target_user_id, role=role, source=source,
                           granted_by=actor_user_id, granted_at=now)
            db.add(row)
        else:
            row.revoked_at = None
            row.revoked_by = None
            row.source = source
            row.granted_by = actor_user_id
            row.granted_at = now
        _audit(db, user_id=target_user_id, role=role, action="grant", source=source,
               actor_user_id=actor_user_id, at=now)
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.query(UserRole).filter_by(user_id=target_user_id, role=role).first()
        if row is None:
            raise
    return row


# :now is bound as DateTime so SQLAlchemy sends it as a proper timestamp parameter.
_REVOKE_PLAIN = text(
    "UPDATE user_roles SET revoked_at = :now, revoked_by = :actor "
    "WHERE user_id = :target AND role = :role AND revoked_at IS NULL"
).bindparams(bindparam("now", type_=DateTime))

_REVOKE_ADMIN_GUARDED = text(
    "UPDATE user_roles SET revoked_at = :now, revoked_by = :actor "
    "WHERE user_id = :target AND role = 'admin' AND revoked_at IS NULL AND ("
    " EXISTS (SELECT 1 FROM users t WHERE t.id = :target AND t.is_active IS FALSE)"
    " OR (SELECT COUNT(*) FROM user_roles ur JOIN users u ON u.id = ur.user_id"
    "     WHERE ur.role = 'admin' AND ur.revoked_at IS NULL"
    "     AND u.is_active IS NOT FALSE AND COALESCE(u.oauth_provider, '') != 'dev'"
    "     AND ur.user_id != :target) >= 1)"
).bindparams(bindparam("now", type_=DateTime))

# Two-int advisory keys occupy a different namespace from scheduler bigint keys.
# Transaction scope releases this on commit/rollback, including a failed guard.
_ADMIN_REVOKE_LOCK = text("SELECT pg_advisory_xact_lock(1313231954, 1)")


def revoke_role(db: Session, *, target_user_id: int, role: str, actor_user_id: Optional[int],
                source: str) -> None:
    if role not in ROLES:
        raise RoleError("invalid_role")
    if db.get(User, target_user_id) is None:
        raise RoleError("not_found")
    now = _now()
    params = {"now": now, "actor": actor_user_id, "target": target_user_id}
    if role == "admin":
        # A guarded count alone has write skew: both transactions can see the
        # other admin before either commits. Wait first, then evaluate the
        # count/update in a new READ COMMITTED statement snapshot.
        db.execute(_ADMIN_REVOKE_LOCK)
        result = db.execute(_REVOKE_ADMIN_GUARDED, params)
    else:
        result = db.execute(_REVOKE_PLAIN, {**params, "role": role})
    if result.rowcount == 1:
        _audit(db, user_id=target_user_id, role=role, action="revoke", source=source,
               actor_user_id=actor_user_id, at=now)
        db.commit()
        return
    held = (
        db.query(UserRole.id)
        .filter(UserRole.user_id == target_user_id, UserRole.role == role,
                UserRole.revoked_at.is_(None))
        .first()
    )
    db.rollback()
    if held is not None:
        raise RoleError("last_admin")
    # does not hold the role: no-op


def active_admin_count(db: Session) -> int:
    return int(db.execute(text(
        "SELECT COUNT(*) FROM user_roles ur JOIN users u ON u.id = ur.user_id "
        "WHERE ur.role = 'admin' AND ur.revoked_at IS NULL "
        "AND u.is_active IS NOT FALSE AND COALESCE(u.oauth_provider, '') != 'dev'"
    )).scalar() or 0)


def list_changes(db: Session, limit: int = 50) -> List[RoleAudit]:
    return db.query(RoleAudit).order_by(RoleAudit.id.desc()).limit(limit).all()


# ---- OAuth bootstrap ---------------------------------------------------------

def bootstrap_eligible(login_email: Optional[str], login_email_verified: bool) -> bool:
    if login_email_verified is not True or not isinstance(login_email, str):
        return False
    return login_email.strip().lower() in settings.admin_emails_set


def bootstrap_admin_for_login(db: Session, *, user, login_email: Optional[str],
                              login_email_verified: bool) -> bool:
    """Grant admin once per address from THIS login's verified provider claim.

    Flush-only: never commits or rolls back. The stored users.email never counts. Any existing
    admin row (active or revoked) for the user blocks a grant, so a manual revoke sticks (Q3).
    """
    if not bootstrap_eligible(login_email, login_email_verified):
        return False
    if not _is_active(user) or _is_dev(user):
        return False
    if db.query(UserRole.id).filter_by(user_id=user.id, role="admin").first() is not None:
        return False
    now = datetime.utcnow()
    db.add(UserRole(user_id=user.id, role="admin", source="bootstrap", granted_by=None,
                    granted_at=now))
    _audit(db, user_id=user.id, role="admin", action="grant", source="bootstrap",
           actor_user_id=None, at=now)
    db.flush()
    return True
