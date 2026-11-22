"""Admin role management endpoints (D-04). Mounted under the guarded /admin router."""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from src.core import roles as roles_svc
from src.core.database import get_db
from src.core.identity import resolve_request_user
from src.models import User, UserRole

router = APIRouter()

_STATUS = {"not_found": 404, "inactive_user": 409, "last_admin": 409, "invalid_role": 422}


class RoleBody(BaseModel):
    user_id: int
    role: Literal["admin", "analyst"]


def _username(db: Session, user_id: Optional[int]) -> Optional[str]:
    if user_id is None:
        return None
    user = db.get(User, user_id)
    return user.username if user is not None else None


def _user_shape(db: Session, user: User, caller_id: int) -> dict:
    rows = (db.query(UserRole).filter(UserRole.user_id == user.id, UserRole.revoked_at.is_(None))
            .order_by(UserRole.role).all())
    held_admin = any(r.role == "admin" for r in rows)
    last = held_admin and user.is_active is not False and roles_svc.active_admin_count(db) == 1
    return {
        "id": user.id, "username": user.username, "email": user.email,
        "display_name": user.display_name, "is_active": user.is_active is not False,
        "is_self": user.id == caller_id, "is_last_active_admin": bool(last),
        "roles": [{"role": r.role, "source": r.source,
                   "set_by_username": _username(db, r.granted_by) if r.source == "manual" else None,
                   "set_at": r.granted_at} for r in rows],
    }


@router.get("/roles")
def get_roles(db: Session = Depends(get_db)):
    changes = []
    for row in roles_svc.list_changes(db, 50):
        verb = "granted" if row.action == "grant" else "removed"
        changes.append({"at": row.at, "user_username": _username(db, row.user_id),
                        "change": f"{verb}_{row.role}",
                        "actor_username": _username(db, row.actor_user_id),
                        "source": row.source})
    return {"active_admin_count": roles_svc.active_admin_count(db), "changes": changes}


def _caller(request: Request, db: Session = Depends(get_db)) -> User:
    return resolve_request_user(db, request)


@router.get("/roles/users")
def find_users(query: str = Query(""), caller: User = Depends(_caller), db: Session = Depends(get_db)):
    q = query.strip().lower()
    if not q or len(q) > 254:
        raise HTTPException(status_code=422, detail="invalid_query")
    user = (db.query(User).filter((func.lower(User.email) == q) | (func.lower(User.username) == q))
            .order_by(User.id).first())
    return {"users": [_user_shape(db, user, caller.id)] if user is not None else []}


def _change(fn, body: RoleBody, caller: User, db: Session) -> dict:
    try:
        fn(db, target_user_id=body.user_id, role=body.role, actor_user_id=caller.id, source="manual")
    except roles_svc.RoleError as exc:
        raise HTTPException(status_code=_STATUS.get(exc.code, 422), detail=exc.code)
    db.expire_all()
    return {"user": _user_shape(db, db.get(User, body.user_id), caller.id)}


@router.post("/roles/grant")
def grant(body: RoleBody, caller: User = Depends(_caller), db: Session = Depends(get_db)):
    return _change(roles_svc.grant_role, body, caller, db)


@router.post("/roles/revoke")
def revoke(body: RoleBody, caller: User = Depends(_caller), db: Session = Depends(get_db)):
    return _change(roles_svc.revoke_role, body, caller, db)
