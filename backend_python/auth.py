import datetime
import hashlib
import os
from pathlib import Path
from typing import Optional
import uuid

import bcrypt
import jwt
from dotenv import load_dotenv
from fastapi import HTTPException, Request, Response, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

env_path = Path(__file__).resolve().parent / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path)
else:
    load_dotenv()

def _get_secret_key() -> str:
    """Return JWT_SECRET from environment or fail fast if missing."""
    secret = os.getenv("JWT_SECRET")
    if not secret:
        raise RuntimeError("JWT_SECRET environment variable must be set.")
    return secret


ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 15
REFRESH_TOKEN_EXPIRE_DAYS = 7
RESET_TOKEN_EXPIRE_MINUTES = 15
ACCESS_TOKEN_COOKIE_NAME = "pulsetask_access_token"
REFRESH_TOKEN_COOKIE_NAME = "pulsetask_refresh_token"

security = HTTPBearer(auto_error=False)


def hash_token(raw_token: str) -> str:
    """Return a SHA-256 hex digest of a raw token for safe DB storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def set_auth_cookie(response: Response, token: str, refresh_token: Optional[str] = None) -> None:
    """Attach short-lived HttpOnly access cookie (and optional refresh cookie) to the response."""
    is_prod = os.getenv("VERCEL") == "1" or os.getenv("ENV", "").lower() == "production"
    response.set_cookie(
        key=ACCESS_TOKEN_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=is_prod,
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )
    if refresh_token:
        response.set_cookie(
            key=REFRESH_TOKEN_COOKIE_NAME,
            value=refresh_token,
            httponly=True,
            secure=is_prod,
            samesite="lax",
            max_age=REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60,
            path="/api/auth",
        )


def clear_auth_cookie(response: Response) -> None:
    """Clear the HttpOnly access and refresh cookies."""
    response.delete_cookie(key=ACCESS_TOKEN_COOKIE_NAME, path="/")
    response.delete_cookie(key=REFRESH_TOKEN_COOKIE_NAME, path="/api/auth")


def validate_password_bytes(password: str) -> None:
    """Validate that a password is non-empty and fits within bcrypt's 72-byte limit."""
    if not password or not password.strip() or len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 non-whitespace characters.")
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Password must be at most 72 bytes.")


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt with automatic salt."""
    pw_bytes = password.encode("utf-8")
    if len(pw_bytes) > 72:
        raise ValueError("Password exceeds bcrypt's 72-byte limit.")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pw_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against the stored bcrypt hash."""
    try:
        pw_bytes = plain_password.encode("utf-8")
        if len(pw_bytes) > 72:
            return False
        return bcrypt.checkpw(pw_bytes, hashed_password.encode("utf-8"))
    except Exception:
        return False


def create_access_token(user_id: str, email: str, name: Optional[str] = None) -> str:
    """Generate a short-lived (15 min) JWT access token."""
    now = datetime.datetime.now(datetime.timezone.utc)
    expire = now + datetime.timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": user_id,
        "email": email,
        "name": name or "",
        "purpose": "access",
        "exp": expire,
        "iat": now,
    }
    return jwt.encode(payload, _get_secret_key(), algorithm=ALGORITHM)


def create_refresh_token(user_id: str, email: str, name: Optional[str] = None) -> str:
    """Generate a 7-day revocable JWT refresh token."""
    now = datetime.datetime.now(datetime.timezone.utc)
    expire = now + datetime.timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    payload = {
        "sub": user_id,
        "email": email,
        "name": name or "",
        "purpose": "refresh",
        "jti": uuid.uuid4().hex,
        "exp": expire,
        "iat": now,
    }
    return jwt.encode(payload, _get_secret_key(), algorithm=ALGORITHM)


def create_reset_token(user_id: str, email: str) -> str:
    """Generate a short-lived (15 min) single-purpose password reset token."""
    now = datetime.datetime.now(datetime.timezone.utc)
    expire = now + datetime.timedelta(minutes=RESET_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": user_id,
        "email": email,
        "purpose": "reset",
        "exp": expire,
        "iat": now,
    }
    return jwt.encode(payload, _get_secret_key(), algorithm=ALGORITHM)


def decode_access_token(token: str) -> Optional[dict]:
    """Decode and validate a JWT token."""
    try:
        return jwt.decode(token, _get_secret_key(), algorithms=[ALGORITHM])
    except Exception:
        return None


def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
    request: Request = None,
) -> Optional[dict]:
    """Extract current user from Bearer header or HttpOnly cookie; raise 401 if invalid, None if absent."""
    raw_token = credentials.credentials if credentials and credentials.credentials else None
    if not raw_token and request is not None:
        raw_token = request.cookies.get(ACCESS_TOKEN_COOKIE_NAME)
    if not raw_token:
        return None
    payload = decode_access_token(raw_token)
    if not payload or "sub" not in payload or payload.get("purpose", "access") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return {
        "id": payload["sub"],
        "email": payload.get("email"),
        "name": payload.get("name"),
    }


def get_current_user_required(
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
    request: Request = None,
) -> dict:
    """Require an authenticated user via Bearer token or HttpOnly cookie, otherwise raise 401."""
    user = get_current_user_optional(credentials, request=request)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
