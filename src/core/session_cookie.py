"""httpOnly auth cookie helpers and sliding-session constants."""
from datetime import timedelta

from src.config import settings

SLIDING_REISSUE_AFTER = timedelta(days=7)
MAX_SESSION_AGE = timedelta(days=90)


def _secure() -> bool:
    return settings.environment != "development"


def set_auth_cookie(response, token: str) -> None:
    response.set_cookie(
        settings.auth_cookie_name,
        token,
        max_age=settings.jwt_expiration_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=_secure(),
        path="/",
    )


def clear_auth_cookie(response) -> None:
    response.delete_cookie(
        settings.auth_cookie_name, path="/", samesite="lax", httponly=True, secure=_secure()
    )
