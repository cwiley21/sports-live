"""Shared helpers for auth tests."""
from datetime import datetime, timedelta, timezone

import jwt

from src.config import settings
from src.core.token import create_access_token
from src.models import AuthSession


def make_session(db, user, created_at=None):
    s = AuthSession(user_id=user.id)
    if created_at is not None:
        s.created_at = created_at
    db.add(s)
    db.commit()
    return s


def make_session_token(db, user):
    """Create an AuthSession row and mint a token bound to it."""
    s = make_session(db, user)
    return create_access_token(user.id, user.email, sid=s.id)


def aged_token(user, sid, age: timedelta, include_sid=True):
    """Token issued `age` ago, valid for 30 days from issue."""
    iat = datetime.now(timezone.utc) - age
    claims = {
        "sub": str(user.id),
        "email": user.email,
        "iat": int(iat.timestamp()),
        "exp": int((iat + timedelta(days=30)).timestamp()),
    }
    if include_sid:
        claims["sid"] = sid
    return jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
