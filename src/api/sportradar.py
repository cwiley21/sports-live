"""Role-gated, read-only preview of stored Sportradar NBA values (OQ-1, D-06).

Analyst and admin only. admin_notes is added for admins and the key is absent for analysts.
DB-only: no write, no enqueue, no provider call. Mounted in main.py by plan 13-15.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from src.analytics import access
from src.analytics.metrics.nba_sportradar_catalog import CATALOG
from src.core.database import get_db
from src.core.identity import get_optional_user
from src.core.roles import require_role
from src.sportradar import status
from src.sportradar.preview import build_preview

router = APIRouter(prefix="/sportradar", tags=["sportradar"])


@router.get("/preview", dependencies=[Depends(require_role("analyst"))])
def get_preview(
    request: Request,
    response: Response,
    period_key: Optional[str] = Query(None, pattern=r"^\d{4}(:[A-Z]{3})?$"),
    entity_type: Literal["team", "player"] = Query("team"),
    metric_key: Optional[str] = Query(None, max_length=80),
    q: Optional[str] = Query(None, max_length=60),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    user = get_optional_user(db, request)
    roles = access.viewer_roles(db, user)
    if not access.can_see_restricted(roles):
        raise HTTPException(status_code=403, detail="forbidden")
    if metric_key is not None and metric_key not in CATALOG:
        raise HTTPException(status_code=422, detail="invalid_metric")
    body = build_preview(db, period_key=period_key, entity_type=entity_type, metric_key=metric_key,
                         q=q, limit=limit, offset=offset)
    if "admin" in roles:
        body["admin_notes"] = {
            "unlinked_count": status.unlinked_player_count(db),
            "key_rejected": status.auth_rejected(db),
            "provider_enabled": status.provider_enabled(),
        }
    response.headers["Cache-Control"] = "private"
    response.headers["Vary"] = "Authorization, Cookie"
    return body
