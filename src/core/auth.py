"""OAuth configuration and authentication utilities."""

from authlib.integrations.starlette_client import OAuth, OAuthError
from authlib.integrations.starlette_client import StarletteOAuth2App
from starlette.requests import Request
from fastapi import HTTPException, status
from sqlalchemy.orm import Session
from typing import Optional, Dict, Any
from src.config import settings
from src.core import roles
from src.core.token import create_access_token
from src.models import User, UserIdentity, AuthSession
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

oauth = OAuth()

# Google OAuth (will be enabled when credentials are available)
if settings.oauth_google_client_id:
    oauth.register(
        name="google",
        client_id=settings.oauth_google_client_id,
        client_secret=settings.oauth_google_client_secret,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )

# Discord OAuth (will be enabled when credentials are available)
if settings.oauth_discord_client_id:
    oauth.register(
        name="discord",
        client_id=settings.oauth_discord_client_id,
        client_secret=settings.oauth_discord_client_secret,
        access_token_url="https://discord.com/api/oauth2/token",
        authorize_url="https://discord.com/api/oauth2/authorize",
        api_base_url="https://discordapp.com/api/",
        client_kwargs={"scope": "identify email"},
    )

# GitHub OAuth (will be enabled when credentials are available)
if settings.oauth_github_client_id:
    oauth.register(
        name="github",
        client_id=settings.oauth_github_client_id,
        client_secret=settings.oauth_github_client_secret,
        access_token_url="https://github.com/login/oauth/access_token",
        authorize_url="https://github.com/login/oauth/authorize",
        api_base_url="https://api.github.com/",
        client_kwargs={"scope": "read:user user:email"},
    )

# Apple OAuth intentionally not registered: AUTH-02 deferred (needs paid developer account,
# HTTPS return URL, rotating ES256 client secret and POST form_post callback).
# See .planning/phases/08-auth-wiring/08-RESEARCH.md (Apple section).


class AuthCallbackError(HTTPException):
    """A refused sign-in with a fixed `code` that is safe to put in the /login redirect."""

    def __init__(self, status_code: int, code: str, detail: str):
        super().__init__(status_code=status_code, detail=detail)
        self.code = code


def get_oauth_providers():
    """Get list of available OAuth providers."""
    providers = []
    if settings.oauth_google_client_id:
        providers.append("google")
    if settings.oauth_discord_client_id:
        providers.append("discord")
    if settings.oauth_github_client_id:
        providers.append("github")
    return providers


def public_display_name(user) -> str:
    """Name safe to show to other users (never the email-derived username)."""
    if user is None:
        return "Anonymous"
    return (user.display_name or "").strip() or f"Player #{user.id}"


def _unique_username(db: Session, base: str) -> str:
    candidate = base[:50]
    n = 1
    while db.query(User).filter(User.username == candidate).first() is not None:
        n += 1
        suffix = f"_{n}"
        candidate = base[: 50 - len(suffix)] + suffix
    return candidate


def _apply_verified_email(db: Session, user: User, email: str) -> None:
    """Record what a login to this row's own identity proved about its email.

    The same address proves a row from before verification was recorded. A new address replaces
    the old one, so the address the owner left stops matching this account for linking. If another
    account holds the new address, the old one is kept but no longer trusted.
    """
    if user.email == email:
        if user.email_verified is True:
            return
        user.email_verified = True
    elif db.query(User).filter(User.email == email, User.id != user.id).first() is None:
        user.email = email
        user.email_verified = True
    else:
        user.email_verified = False
    user.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(user)


async def handle_oauth_callback(
    provider: str,
    request: Request,
    db: Session
) -> Dict[str, Any]:
    """
    Handle OAuth callback from provider.

    Returns a dict with user data and an access token bound to a new AuthSession.
    Raises HTTPException (400/401/403/409) on failure.
    """
    try:
        oauth_client: StarletteOAuth2App = oauth.create_client(provider)
        token = await oauth_client.authorize_access_token(request)
        email_verified = False

        if provider == "google":
            user_info = token.get("userinfo") or {}
            oauth_id = user_info.get("sub")
            email = user_info.get("email")
            email_verified = bool(user_info.get("email_verified"))
            display_name = user_info.get("name")
            avatar_url = user_info.get("picture")
        elif provider == "discord":
            user_info = await oauth_client.get("users/@me", token=token)
            user_data = user_info.json()
            oauth_id = user_data.get("id")
            email = user_data.get("email")
            email_verified = bool(user_data.get("verified"))
            display_name = user_data.get("global_name") or user_data.get("username")
            avatar_hash = user_data.get("avatar")
            avatar_url = (
                f"https://cdn.discordapp.com/avatars/{oauth_id}/{avatar_hash}.png"
                if avatar_hash and oauth_id else None
            )
        elif provider == "github":
            user_info = await oauth_client.get("user", token=token)
            user_data = user_info.json()
            oauth_id = user_data.get("id")
            display_name = user_data.get("name") or user_data.get("login")
            avatar_url = user_data.get("avatar_url")
            email = user_data.get("email")
            try:
                email_resp = await oauth_client.get("user/emails", token=token)
                email_list = email_resp.json()
                if not isinstance(email_list, list):
                    email_list = []
            except Exception:
                logger.warning("GitHub user/emails lookup failed; treating email as unverified")
                email_list = []
            best = next((e for e in email_list if e.get("primary") and e.get("verified")), None)
            if best:
                email = best.get("email")
                email_verified = True
            elif email:
                match = next((e for e in email_list if (e.get("email") or "").lower() == email.lower()), None)
                email_verified = bool(match and match.get("verified"))
            elif email_list:
                email = email_list[0].get("email")
                email_verified = bool(email_list[0].get("verified"))
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown OAuth provider: {provider}"
            )

        oauth_id = str(oauth_id) if oauth_id is not None else None
        email = email.strip().lower() if isinstance(email, str) else None

        if not email or not oauth_id:
            raise AuthCallbackError(
                status.HTTP_400_BAD_REQUEST, "email_missing", "Missing email or ID from OAuth provider"
            )

        # A stored identity decides who this is, whatever email the provider reports today.
        identity = db.query(UserIdentity).filter(
            UserIdentity.provider == provider,
            UserIdentity.provider_user_id == oauth_id,
        ).first()
        user = db.get(User, identity.user_id) if identity is not None else None

        if user is None:
            # The row's own provider pair is also an identity (the row is given one below).
            user = db.query(User).filter(
                User.oauth_provider == provider,
                User.oauth_id == oauth_id
            ).first()

        if user is None:
            existing = db.query(User).filter(User.email == email).first()
            if existing is not None:
                # Link only when both sides are proven: this login's email is verified AND the
                # row's own email was verified by a provider. An unproven row may have been
                # created by someone else with this address (pre-account hijacking).
                if not email_verified or existing.email_verified is not True:
                    raise AuthCallbackError(
                        status.HTTP_409_CONFLICT,
                        "email_conflict",
                        "An account with this email already exists. Sign in with the provider you used originally.",
                    )
                user = existing  # verified email: link to the existing account

        if user is None:
            if not email_verified:
                raise AuthCallbackError(
                    status.HTTP_403_FORBIDDEN,
                    "email_unverified",
                    "Please verify your email with this provider, then sign in again.",
                )
            local = email.split("@")[0]
            user = User(
                username=_unique_username(db, f"{local[:30]}_{oauth_id[:8]}"),
                email=email,
                email_verified=True,
                oauth_provider=provider,
                oauth_id=oauth_id,
                display_name=(display_name or local)[:32],
                avatar_url=avatar_url,
                is_active=True
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        else:
            if user.is_active is False:
                raise AuthCallbackError(status.HTTP_403_FORBIDDEN, "account_disabled", "Account is disabled")
            if email_verified:
                _apply_verified_email(db, user, email)
            if not user.avatar_url and avatar_url:
                user.avatar_url = avatar_url
                user.updated_at = datetime.utcnow()
                db.commit()
                db.refresh(user)

        if identity is None:
            db.add(UserIdentity(user_id=user.id, provider=provider, provider_user_id=oauth_id))
            db.commit()

        # Optional ADMIN_EMAILS bootstrap from THIS login's provider-verified claim. It must never
        # break sign-in: the write lives in a savepoint and any failure is logged and dropped.
        try:
            if roles.bootstrap_eligible(email, email_verified):
                with db.begin_nested():
                    roles.bootstrap_admin_for_login(
                        db, user=user, login_email=email, login_email_verified=email_verified
                    )
        except Exception as exc:
            logger.warning("Admin bootstrap skipped for user %s: %s", user.id, type(exc).__name__)
            try:
                db.rollback()  # everything before this point is already committed
            except Exception:
                logger.exception("Session reset after bootstrap failure failed")

        ua =(request.headers.get("user-agent") or "")[:255] or None
        session = AuthSession(user_id=user.id, user_agent=ua)
        db.add(session)
        db.commit()
        db.refresh(session)

        access_token = create_access_token(
            user_id=user.id,
            email=user.email,
            oauth_provider=user.oauth_provider,
            oauth_id=user.oauth_id,
            sid=session.id,
        )

        return {
            "user_id": user.id,
            "username": user.username,
            "email": user.email,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "oauth_provider": provider,
            "access_token": access_token
        }

    except HTTPException:
        raise
    except OAuthError as e:
        # The error text can come from the callback query string, so it stays out of the response.
        logger.warning("OAuth error on %s callback: %r", provider, e)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="OAuth sign-in failed"
        )
    except Exception as e:
        logger.exception("OAuth callback failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication error"
        )
