"""JWT token generation and validation utilities."""

from datetime import datetime, timedelta, timezone
import jwt
from jwt import PyJWTError
from passlib.context import CryptContext
from pydantic import BaseModel
from typing import Optional
from src.config import settings

# Password hashing context
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class TokenData(BaseModel):
    """Token payload data."""
    sub: str  # user_id
    email: str
    oauth_provider: Optional[str] = None
    oauth_id: Optional[str] = None
    sid: Optional[str] = None
    iat: Optional[int] = None


def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash."""
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(user_id: int, email: str, oauth_provider: Optional[str] = None, oauth_id: Optional[str] = None, sid: Optional[str] = None) -> str:
    """
    Create a JWT access token.
    
    Args:
        user_id: User ID to encode
        email: User email to encode
        oauth_provider: OAuth provider if OAuth user
        oauth_id: OAuth ID if OAuth user
        
    Returns:
        Encoded JWT token
    """
    expire = datetime.now(timezone.utc) + timedelta(hours=settings.jwt_expiration_hours)
    
    to_encode = {
        "sub": str(user_id),
        "email": email,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    
    if oauth_provider:
        to_encode["oauth_provider"] = oauth_provider
    if oauth_id:
        to_encode["oauth_id"] = oauth_id
    if sid:
        to_encode["sid"] = sid
    
    encoded_jwt = jwt.encode(
        to_encode,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm
    )
    return encoded_jwt


def verify_token(token: str) -> Optional[TokenData]:
    """
    Verify and decode a JWT token.
    
    Args:
        token: JWT token to verify
        
    Returns:
        TokenData if valid, None if invalid
    """
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm]
        )
        user_id: str = payload.get("sub")
        email: str = payload.get("email")
        oauth_provider: Optional[str] = payload.get("oauth_provider")
        oauth_id: Optional[str] = payload.get("oauth_id")
        
        if user_id is None or email is None:
            return None
            
        return TokenData(
            sub=user_id,
            email=email,
            oauth_provider=oauth_provider,
            oauth_id=oauth_id,
            sid=payload.get("sid"),
            iat=payload.get("iat"),
        )
    except PyJWTError:
        return None
