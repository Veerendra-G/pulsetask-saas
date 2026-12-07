"""Authentication router: registration, login, password reset, and verified OAuth sync."""

from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
import time
import uuid
from typing import Any, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from psycopg2 import errors as pg_errors
from psycopg2.extras import RealDictCursor

from auth import (
    REFRESH_TOKEN_COOKIE_NAME,
    REFRESH_TOKEN_EXPIRE_DAYS,
    clear_auth_cookie,
    create_access_token,
    create_refresh_token,
    create_reset_token,
    decode_access_token,
    get_current_user_required,
    hash_password,
    hash_token,
    set_auth_cookie,
    validate_password_bytes,
    verify_password,
)
from models import (
    AuthResponse,
    ForgotPasswordRequest,
    GoogleAuthRequest,
    RefreshTokenRequest,
    ResetPasswordRequest,
    SocialAuthRequest,
    UserLogin,
    UserPreferencesUpdate,
    UserRegister,
    UserResponse,
)
from shared import (
    get_db,
    rate_limit,
    row_to_user_dict,
    send_password_reset_email,
    validate_email_format,
    verify_clerk_session,
    verify_google_id_token,
)

logger = logging.getLogger("pulsetask.auth")
router = APIRouter(prefix="/auth", tags=["Authentication"])


def _hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _issue_session_tokens(
    cur: Any,
    conn: Any,
    response: Response,
    user_row: dict,
    picture_override: Optional[str] = None,
    provider_default: str = "local",
) -> dict:
    """Issue a 15-min access token + 7-day revocable refresh token and set HttpOnly cookies."""
    access_token = create_access_token(
        user_id=user_row["id"],
        email=user_row["email"],
        name=user_row.get("name"),
    )
    refresh_token = create_refresh_token(
        user_id=user_row["id"],
        email=user_row["email"],
        name=user_row.get("name"),
    )
    refresh_exp = datetime.now(timezone.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    try:
        cur.execute(
            """
            INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at)
            VALUES (%s, %s, %s, %s);
            """,
            (f"rft-{uuid.uuid4().hex[:16]}", user_row["id"], hash_token(refresh_token), refresh_exp),
        )
        conn.commit()
    except Exception as exc:
        logger.warning("Could not persist refresh token for %s: %s", user_row["id"], exc)
        try:
            conn.rollback()
        except Exception:
            pass
    set_auth_cookie(response, access_token, refresh_token=refresh_token)
    return {
        "token": access_token,
        "refreshToken": refresh_token,
        "token_type": "bearer",
        "user": row_to_user_dict(user_row, picture_override=picture_override, provider_default=provider_default),
    }


def _upsert_verified_oauth_user(
    conn: Any,
    response: Response,
    provider: str,
    credential: Optional[str],
    clerk_session_id: Optional[str],
    default_name_style: str = "title",
) -> dict:
    """Verify OAuth token/session server-side and upsert user in PostgreSQL."""
    verified = None
    clerk_secret = os.getenv("CLERK_SECRET_KEY")
    if clerk_session_id and clerk_secret:
        verified = verify_clerk_session(clerk_session_id, clerk_secret)
    if not verified and credential:
        verified = verify_google_id_token(credential)

    if not verified or not verified.get("email"):
        raise HTTPException(
            status_code=401,
            detail="OAuth verification failed. A valid Clerk session or Google ID token is required.",
        )

    email = validate_email_format(verified["email"])
    name = (verified.get("name") or "").strip()
    picture = verified.get("picture")
    if not name:
        raw_prefix = email.split("@")[0]
        name = (
            raw_prefix.replace(".", " ").replace("_", " ").title()
            if default_name_style == "title"
            else raw_prefix.capitalize()
        )

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM users WHERE email = %s;", (email,))
            user_row = cur.fetchone()

            if not user_row:
                user_id = f"user-{provider}-{uuid.uuid4().hex[:16]}"
                dummy_hash = f"{provider}_oauth_{int(time.time())}"
                cur.execute(
                    """
                    INSERT INTO users (id, email, password_hash, name, avatar_url, provider)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, email, name, avatar_url, provider, created_at;
                    """,
                    (user_id, email, dummy_hash, name, picture, provider),
                )
                user_row = cur.fetchone()
                conn.commit()
            elif picture and not user_row.get("avatar_url"):
                try:
                    cur.execute(
                        "UPDATE users SET avatar_url = %s, provider = %s WHERE id = %s;",
                        (picture, provider, user_row["id"]),
                    )
                    conn.commit()
                except Exception:
                    pass

            return _issue_session_tokens(
                cur, conn, response, user_row, picture_override=picture, provider_default=provider
            )
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"{provider.capitalize()} sign in failed.")


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(
    user_data: UserRegister,
    response: Response,
    conn: Any = Depends(get_db),
    _: None = Depends(rate_limit("auth_register", max_requests=5, window_seconds=60)),
):
    email = validate_email_format(user_data.email)
    validate_password_bytes(user_data.password)

    user_id = f"user-{uuid.uuid4().hex[:16]}"
    hashed = hash_password(user_data.password)
    name = (user_data.name or email.split("@")[0]).strip()

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id FROM users WHERE email = %s;", (email,))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="This email is already registered. Please sign in.")

            cur.execute(
                """
                INSERT INTO users (id, email, password_hash, name)
                VALUES (%s, %s, %s, %s)
                RETURNING id, email, name, created_at;
                """,
                (user_id, email, hashed, name),
            )
            user_row = cur.fetchone()
            if not user_row:
                raise HTTPException(status_code=409, detail="This email is already registered. Please sign in.")
            conn.commit()

            return _issue_session_tokens(cur, conn, response, user_row)
    except HTTPException:
        raise
    except pg_errors.UniqueViolation:
        conn.rollback()
        raise HTTPException(status_code=409, detail="This email is already registered. Please sign in.")
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Registration failed due to an internal error.")


@router.post("/login", response_model=AuthResponse)
def login(
    creds: UserLogin,
    response: Response,
    conn: Any = Depends(get_db),
    _: None = Depends(rate_limit("auth_login", max_requests=10, window_seconds=60)),
):
    email = validate_email_format(creds.email)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM users WHERE email = %s;", (email,))
            user_row = cur.fetchone()

            if not user_row or not verify_password(creds.password, user_row["password_hash"]):
                raise HTTPException(status_code=401, detail="Invalid email or password.")

            return _issue_session_tokens(cur, conn, response, user_row)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Login failed due to an internal error.")


@router.post("/forgot-password")
def forgot_password(
    payload: ForgotPasswordRequest,
    conn: Any = Depends(get_db),
    _: None = Depends(rate_limit("auth_forgot_password", max_requests=5, window_seconds=60)),
):
    email = validate_email_format(payload.email)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id, email FROM users WHERE email = %s;", (email,))
            user_row = cur.fetchone()
            if user_row:
                reset_token = create_reset_token(user_id=user_row["id"], email=user_row["email"])
                token_hash = _hash_reset_token(reset_token)
                expires_at = datetime.now(timezone.utc) + timedelta(minutes=20)
                cur.execute(
                    """
                    INSERT INTO password_reset_tokens (id, user_id, token_hash, expires_at)
                    VALUES (%s, %s, %s, %s);
                    """,
                    (f"rst-{uuid.uuid4().hex[:16]}", user_row["id"], token_hash, expires_at),
                )
                conn.commit()
                send_password_reset_email(user_row["email"], reset_token)
    except Exception as exc:
        logger.warning("Forgot-password processing warning for %s: %s", email, exc)
        try:
            conn.rollback()
        except Exception:
            pass

    return {
        "success": True,
        "email": email,
        "message": "If an account exists for that email, password reset instructions have been sent.",
    }


@router.post("/reset-password")
def reset_password(
    payload: ResetPasswordRequest,
    conn: Any = Depends(get_db),
    _: None = Depends(rate_limit("auth_reset_password", max_requests=5, window_seconds=60)),
):
    email = validate_email_format(payload.email)
    if not payload.token:
        raise HTTPException(status_code=400, detail="A valid password reset token is required.")
    token_data = decode_access_token(payload.token)
    if (
        not token_data
        or token_data.get("purpose") != "reset"
        or (token_data.get("email") or "").lower() != email
    ):
        raise HTTPException(status_code=401, detail="Invalid or expired password reset token.")

    validate_password_bytes(payload.new_password)
    new_hash = hash_password(payload.new_password)
    token_hash = _hash_reset_token(payload.token)

    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id FROM users WHERE email = %s;", (email,))
            user_row = cur.fetchone()
            if not user_row:
                raise HTTPException(status_code=404, detail="No account found with this email address.")

            cur.execute(
                """
                SELECT id FROM password_reset_tokens
                WHERE token_hash = %s
                  AND user_id = %s
                  AND used_at IS NULL
                  AND expires_at > CURRENT_TIMESTAMP;
                """,
                (token_hash, user_row["id"]),
            )
            reset_row = cur.fetchone()
            if not reset_row:
                raise HTTPException(status_code=401, detail="Invalid, expired, or already used password reset token.")

            cur.execute("UPDATE users SET password_hash = %s WHERE id = %s;", (new_hash, user_row["id"]))
            cur.execute(
                "UPDATE password_reset_tokens SET used_at = CURRENT_TIMESTAMP WHERE id = %s;",
                (reset_row["id"],),
            )
            cur.execute(
                "UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE user_id = %s AND revoked_at IS NULL;",
                (user_row["id"],),
            )
            conn.commit()
        return {"success": True, "message": "Password updated successfully! You can now sign in with your new password."}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Reset-password failed for %s: %s", email, exc)
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to reset password.")


@router.post("/social", response_model=AuthResponse)
def social_auth(payload: SocialAuthRequest, response: Response, conn: Any = Depends(get_db)):
    provider = (payload.provider or "google").strip().lower()
    return _upsert_verified_oauth_user(
        conn=conn,
        response=response,
        provider=provider,
        credential=payload.credential,
        clerk_session_id=payload.clerkSessionId,
        default_name_style="title",
    )


@router.post("/google", response_model=AuthResponse)
def google_auth(payload: GoogleAuthRequest, response: Response, conn: Any = Depends(get_db)):
    return _upsert_verified_oauth_user(
        conn=conn,
        response=response,
        provider="google",
        credential=payload.credential,
        clerk_session_id=payload.clerkSessionId,
        default_name_style="capitalize",
    )


@router.post("/refresh", response_model=AuthResponse)
def refresh_access_token(
    request: Request,
    response: Response,
    payload: Optional[RefreshTokenRequest] = None,
    conn: Any = Depends(get_db),
    _: None = Depends(rate_limit("auth_refresh", max_requests=20, window_seconds=60)),
):
    """Rotate refresh token and issue a fresh 15-minute access token."""
    raw_refresh = (payload.refreshToken if payload and payload.refreshToken else None) or request.cookies.get(REFRESH_TOKEN_COOKIE_NAME)
    if not raw_refresh:
        raise HTTPException(status_code=401, detail="Refresh token is required.")

    decoded = decode_access_token(raw_refresh)
    if not decoded or decoded.get("purpose") != "refresh" or not decoded.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token.")

    tok_hash = hash_token(raw_refresh)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, user_id FROM refresh_tokens
                WHERE token_hash = %s
                  AND user_id = %s
                  AND revoked_at IS NULL
                  AND expires_at > CURRENT_TIMESTAMP;
                """,
                (tok_hash, decoded["sub"]),
            )
            rt_row = cur.fetchone()
            if not rt_row:
                raise HTTPException(status_code=401, detail="Refresh token has been revoked or expired.")

            cur.execute(
                "SELECT id, email, name, avatar_url, provider, created_at FROM users WHERE id = %s;",
                (decoded["sub"],),
            )
            user_row = cur.fetchone()
            if not user_row:
                raise HTTPException(status_code=401, detail="User account not found.")

            cur.execute("UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE id = %s;", (rt_row["id"],))
            return _issue_session_tokens(cur, conn, response, user_row)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Refresh token error: %s", exc)
        conn.rollback()
        raise HTTPException(status_code=500, detail="Could not refresh session.")


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    payload: Optional[RefreshTokenRequest] = None,
    conn: Any = Depends(get_db),
):
    """Revoke refresh token if present and clear HttpOnly session cookies."""
    raw_refresh = (payload.refreshToken if payload and payload.refreshToken else None) or request.cookies.get(REFRESH_TOKEN_COOKIE_NAME)
    if raw_refresh:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE refresh_tokens SET revoked_at = CURRENT_TIMESTAMP WHERE token_hash = %s AND revoked_at IS NULL;",
                    (hash_token(raw_refresh),),
                )
                conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
    clear_auth_cookie(response)
    return {"success": True, "message": "Signed out successfully."}


@router.get("/me", response_model=UserResponse)
def get_current_user_profile(
    current_user: dict = Depends(get_current_user_required),
    conn: Any = Depends(get_db),
):
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT id, email, name, avatar_url, provider, preferred_lang, created_at FROM users WHERE id = %s;",
                (current_user["id"],),
            )
            user_row = cur.fetchone()
            if not user_row:
                raise HTTPException(status_code=404, detail="User not found")
            return row_to_user_dict(user_row)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to fetch profile.")


@router.patch("/preferences", response_model=UserResponse)
def update_user_preferences(
    payload: UserPreferencesUpdate,
    current_user: dict = Depends(get_current_user_required),
    conn: Any = Depends(get_db),
):
    """Persist the authenticated user's preferred UI language."""
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE users
                SET preferred_lang = %s
                WHERE id = %s
                RETURNING id, email, name, avatar_url, provider, preferred_lang, created_at;
                """,
                (payload.preferredLang, current_user["id"]),
            )
            user_row = cur.fetchone()
            if not user_row:
                raise HTTPException(status_code=404, detail="User not found")
            conn.commit()
            return row_to_user_dict(user_row)
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise HTTPException(status_code=500, detail="Failed to update preferences.")
