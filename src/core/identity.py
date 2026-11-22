"""Single request-identity resolver: the real user, or 401 (dev bypass is explicit)."""

from typing import Optional

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from src.config import settings
from src.core.token import verify_token


def token_from_request(request: Request) -> Optional[str]:
    """Authorization Bearer, else the session cookie. No other cookie can supply an identity."""
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip() or None
    return request.cookies.get(settings.auth_cookie_name) or None


def get_session(db: Session, token_data):
    """Return the AuthSession named by the token's sid, or None."""
    from src.models import AuthSession

    if token_data is None or not token_data.sid:
        return None
    return db.query(AuthSession).filter(AuthSession.id == token_data.sid).first()


def get_optional_user(db: Session, request: Request):
    from src.models import User

    token = token_from_request(request)
    if not token:
        return None
    data = verify_token(token)
    if not data:
        return None
    try:
        user_id = int(data.sub)
    except (TypeError, ValueError):
        return None
    user = db.query(User).filter(User.id == user_id).first()
    if user is None or user.is_active is False:
        return None
    session = get_session(db, data)
    if session is None or session.revoked_at is not None or session.user_id != user.id:
        return None
    return user


def get_or_create_dev_user(db: Session):
    """Return a development user when auth is disabled."""
    from src.models import User

    user = db.query(User).filter(User.username == "dev_user").first()
    if user:
        return user

    user = User(
        username="dev_user",
        email="dev_user@example.com",
        oauth_provider="dev",
        oauth_id="dev_user",
        display_name="Dev User",
        avatar_url=None,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def resolve_request_user(db: Session, request: Request):
    user = get_optional_user(db, request)
    if user is not None:
        return user
    if settings.dev_bypass_enabled:
        return get_or_create_dev_user(db)
    raise HTTPException(status_code=401, detail="Not authenticated")
