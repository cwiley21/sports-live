"""Generic analytics read route. Mounted in main.py by plan 11-19 (path: GET /analytics/metrics/{metric_key}).

Pages are public, so identity is optional: anonymous viewers get public sources only; analyst and
admin viewers also see restricted sources and a private Cache-Control. DB-only, no provider call.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from src.analytics import access, read
from src.core.database import get_db
from src.core.identity import get_optional_user

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/metrics/{metric_key}")
def get_metric_value(
    metric_key: str,
    request: Request,
    response: Response,
    sport: str = Query(...),
    entity_type: str = Query(...),
    entity_key: str = Query(...),
    period_key: str = Query(""),
    scope: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    user = get_optional_user(db, request)
    roles = access.viewer_roles(db, user)
    try:
        envelope = read.read_metric(
            db, metric_key=metric_key, sport=sport, entity_type=entity_type, entity_key=entity_key,
            period_key=period_key, scope=scope, roles=roles)
    except read.MetricNotFound:
        raise HTTPException(status_code=404, detail="not_found")
    except read.InvalidEntity:
        raise HTTPException(status_code=422, detail="invalid_entity")
    if roles:
        response.headers["Cache-Control"] = "private"
    response.headers["Vary"] = "Authorization, Cookie"
    return envelope
