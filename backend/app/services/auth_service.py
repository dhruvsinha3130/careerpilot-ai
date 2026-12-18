import asyncio
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import httpx
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..config import settings
from ..database import db, hash_password, utc_now, verify_password

security = HTTPBearer(auto_error=False)

_RESEND_COOLDOWN_SECONDS = 60
_SIGNUP_DEDUP_SECONDS = 20
_EMAIL_SEND_TIMESTAMPS: Dict[str, float] = {}
_EMAIL_INFLIGHT_LOCKS: Dict[str, asyncio.Lock] = {}


class AuthFlowError(Exception):
    def __init__(
        self,
        status_code: int,
        detail: str,
        code: str = "auth_error",
        retry_after_seconds: int = 0,
    ):
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.retry_after_seconds = retry_after_seconds
        super().__init__(detail)


def _get_email_lock(email: str) -> asyncio.Lock:
    lock = _EMAIL_INFLIGHT_LOCKS.get(email)
    if lock is None:
        lock = asyncio.Lock()
        _EMAIL_INFLIGHT_LOCKS[email] = lock
    return lock


def _email_redirect_url() -> str:
    base = (settings.primary_frontend_url or "").strip().rstrip("/")
    return f"{base}/auth/callback" if base else ""


def _extract_wait_seconds(text: str, default: int = _RESEND_COOLDOWN_SECONDS) -> int:
    m = re.search(r"(?:after|in|wait)\s+(\d+)\s*seconds?", text or "", re.I)
    if m:
        try:
            return max(15, min(900, int(m.group(1))))
        except ValueError:
            pass
    return default


def _remaining_cooldown(email: str, window_seconds: int) -> int:
    last_ts = _EMAIL_SEND_TIMESTAMPS.get(email)
    if not last_ts:
        return 0
    elapsed = time.monotonic() - last_ts
    if elapsed >= window_seconds:
        return 0
    return max(1, int(window_seconds - elapsed + 0.999))


def _record_email_send(email: str) -> None:
    if email:
        _EMAIL_SEND_TIMESTAMPS[email] = time.monotonic()


def _map_supabase_auth_error(
    resp_status: int,
    data: Dict[str, Any],
    email: str = "",
    default_msg: str = "Authentication failed.",
) -> AuthFlowError:
    raw_msg = str(
        data.get("msg")
        or data.get("error_description")
        or data.get("error")
        or data.get("message")
        or default_msg
    ).strip()
    raw_code = str(data.get("error_code") or data.get("code") or "").strip().lower()
    low = f"{raw_code} {raw_msg}".lower()

    if (
        resp_status == 429
        or "over_email_send_rate_limit" in low
        or "email rate limit" in low
        or "rate limit" in low
        or "only request this after" in low
    ):
        wait_sec = _extract_wait_seconds(raw_msg, _RESEND_COOLDOWN_SECONDS)
        _record_email_send(email)
        return AuthFlowError(
            status_code=429,
            detail=(
                f"Email sending limit reached. Please wait {wait_sec} seconds before requesting another email. "
                "If this persists, confirm Resend Custom SMTP is active in Supabase Auth settings."
            ),
            code="email_rate_limit_exceeded",
            retry_after_seconds=wait_sec,
        )

    if "email not confirmed" in low or "email_not_confirmed" in low:
        return AuthFlowError(
            status_code=403,
            detail="Your email address has not been confirmed yet. Check your inbox (and spam folder) or resend the verification email below.",
            code="email_not_confirmed",
        )

    if "already registered" in low or "already been registered" in low or "user_already_exists" in low:
        return AuthFlowError(
            status_code=409,
            detail="An account with this email already exists. Please sign in or resend verification if needed.",
            code="email_already_registered",
        )

    if "otp_expired" in low or "expired" in low or "token has expired" in low:
        return AuthFlowError(
            status_code=400,
            detail="This verification link has expired or already been used. Enter your email below to request a fresh link.",
            code="verification_link_invalid",
        )

    if "invalid" in low and ("otp" in low or "token" in low or "code" in low):
        return AuthFlowError(
            status_code=400,
            detail="This verification link is invalid or already consumed. Please sign in or request a new verification link.",
            code="verification_link_invalid",
        )

    status_out = 401 if resp_status == 401 else (400 if resp_status < 500 else 503)
    return AuthFlowError(status_code=status_out, detail=raw_msg or default_msg, code=raw_code or "auth_error")


def _compute_expires_at(expires_in: Optional[int], expires_at: Optional[int] = None) -> Optional[int]:
    if expires_at:
        return int(expires_at)
    if expires_in:
        return int(time.time()) + int(expires_in)
    return None


def _ensure_user_records(user_id: Optional[str], email: str, full_name: str = "") -> None:
    if not user_id:
        return
    try:
        existing_profile = db.select_one("profiles", id=user_id)
        if not existing_profile:
            db.upsert("profiles", {"id": user_id, "email": email, "full_name": full_name, "updated_at": utc_now()})
            db.upsert("job_preferences", {"user_id": user_id, "updated_at": utc_now()}, conflict_cols=["user_id"])
    except Exception:
        pass


def _create_local_token(user_id: str, email: str, full_name: str = "", kind: str = "access", days: int = 7) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "full_name": full_name,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=days)).timestamp()),
        "provider": "local",
        "kind": kind,
    }
    return jwt.encode(payload, settings.get_jwt_secret(), algorithm="HS256")


async def register_user(email: str, password: str, full_name: str = "") -> Dict[str, Any]:
    email = email.strip().lower()
    if not email or "@" not in email or "." not in email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    if settings.supabase_configured:
        lock = _get_email_lock(email)
        async with lock:
            rem = _remaining_cooldown(email, _SIGNUP_DEDUP_SECONDS)
            if rem > 0:
                raise AuthFlowError(
                    status_code=429,
                    detail=f"A signup confirmation request for this email is already in progress. Please wait {rem}s or check your inbox.",
                    code="cooldown_active",
                    retry_after_seconds=rem,
                )

            redirect_url = _email_redirect_url()
            params = {"redirect_to": redirect_url} if redirect_url else None
            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(
                        f"{settings.SUPABASE_URL}/auth/v1/signup",
                        headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                        params=params,
                        json={"email": email, "password": password, "data": {"full_name": full_name}},
                    )
            except (httpx.TimeoutException, httpx.ConnectError):
                raise HTTPException(
                    status_code=503,
                    detail="Authentication service timed out while contacting Supabase. Please wait a moment and check your inbox before retrying.",
                )

            data = resp.json() if resp.content else {}
            if resp.status_code >= 400:
                raise _map_supabase_auth_error(resp.status_code, data, email=email, default_msg="Signup failed.")

            user_obj = data.get("user") or data
            user_id = user_obj.get("id")
            access_token = data.get("access_token")
            refresh_token = data.get("refresh_token")
            expires_in = data.get("expires_in")
            expires_at = _compute_expires_at(expires_in, data.get("expires_at"))
            identities = user_obj.get("identities")
            obfuscated_existing = isinstance(identities, list) and len(identities) == 0 and access_token is None

            if obfuscated_existing:
                _record_email_send(email)
                return {
                    "user": {"id": user_id, "email": email, "full_name": full_name},
                    "access_token": None,
                    "refresh_token": None,
                    "requires_email_confirmation": True,
                    "email_sent": False,
                    "possible_existing_account": True,
                    "cooldown_seconds": _RESEND_COOLDOWN_SECONDS,
                    "redirect_to": redirect_url,
                    "message": "An account with this email may already be registered. Please try signing in, or use Resend verification if you have not confirmed yet.",
                    "auth_mode": "supabase",
                }

            if user_id:
                _ensure_user_records(user_id, email, full_name)
            if access_token is None:
                _record_email_send(email)

            return {
                "user": {"id": user_id, "email": email, "full_name": full_name},
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_in": expires_in,
                "expires_at": expires_at,
                "requires_email_confirmation": access_token is None,
                "email_sent": access_token is None,
                "cooldown_seconds": _RESEND_COOLDOWN_SECONDS if access_token is None else 0,
                "redirect_to": redirect_url,
                "message": (
                    f"Account created! We sent a verification link to {email}. Click it to activate your account, then sign in."
                    if access_token is None
                    else "Account created and verified."
                ),
                "auth_mode": "supabase",
            }

    # Local auth mode
    existing = db.select_one("local_users", email=email)
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    user_id = str(uuid.uuid4())
    db.upsert(
        "local_users",
        {
            "id": user_id,
            "email": email,
            "password_hash": hash_password(password),
            "full_name": full_name,
            "created_at": utc_now(),
        },
    )
    db.upsert("profiles", {"id": user_id, "email": email, "full_name": full_name, "updated_at": utc_now()})
    db.upsert("job_preferences", {"user_id": user_id, "updated_at": utc_now()}, conflict_cols=["user_id"])
    token = _create_local_token(user_id, email, full_name, kind="access", days=7)
    refresh_token = _create_local_token(user_id, email, full_name, kind="refresh", days=30)
    return {
        "user": {"id": user_id, "email": email, "full_name": full_name},
        "access_token": token,
        "refresh_token": refresh_token,
        "expires_in": 7 * 86400,
        "expires_at": _compute_expires_at(7 * 86400),
        "requires_email_confirmation": False,
        "email_sent": False,
        "cooldown_seconds": 0,
        "auth_mode": "local",
    }


async def resend_verification_email(email: str) -> Dict[str, Any]:
    email = email.strip().lower()
    if not email or "@" not in email or "." not in email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")

    if not settings.supabase_configured:
        return {
            "sent": False,
            "email": email,
            "cooldown_seconds": 0,
            "requires_email_confirmation": False,
            "message": "Local auth mode is active; email confirmation is not required.",
        }

    lock = _get_email_lock(email)
    async with lock:
        rem = _remaining_cooldown(email, _RESEND_COOLDOWN_SECONDS)
        if rem > 0:
            raise AuthFlowError(
                status_code=429,
                detail=f"Please wait {rem} seconds before requesting another verification email.",
                code="cooldown_active",
                retry_after_seconds=rem,
            )

        redirect_url = _email_redirect_url()
        params = {"redirect_to": redirect_url} if redirect_url else None
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{settings.SUPABASE_URL}/auth/v1/resend",
                    headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                    params=params,
                    json={"type": "signup", "email": email},
                )
        except (httpx.TimeoutException, httpx.ConnectError):
            raise HTTPException(
                status_code=503,
                detail="Authentication service timed out while resending verification email. Please wait a moment and retry.",
            )

        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            raise _map_supabase_auth_error(resp.status_code, data, email=email, default_msg="Could not resend verification email.")

        _record_email_send(email)
        return {
            "sent": True,
            "email": email,
            "cooldown_seconds": _RESEND_COOLDOWN_SECONDS,
            "redirect_to": redirect_url,
            "message": f"Verification email sent to {email}. Check your inbox and spam folder.",
        }


async def login_user(email: str, password: str) -> Dict[str, Any]:
    email = email.strip().lower()
    if settings.supabase_configured:
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    f"{settings.SUPABASE_URL}/auth/v1/token?grant_type=password",
                    headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                    json={"email": email, "password": password},
                )
        except (httpx.TimeoutException, httpx.ConnectError):
            raise HTTPException(status_code=503, detail="Authentication service temporarily unavailable. Please retry.")

        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            raise _map_supabase_auth_error(resp.status_code, data, email=email, default_msg="Invalid email or password.")

        user_obj = data.get("user") or data
        user_id = user_obj.get("id")
        full_name = (user_obj.get("user_metadata") or {}).get("full_name", "")
        _ensure_user_records(user_id, email, full_name)
        expires_in = data.get("expires_in")
        return {
            "user": {"id": user_id, "email": email, "full_name": full_name},
            "access_token": data.get("access_token"),
            "refresh_token": data.get("refresh_token"),
            "expires_in": expires_in,
            "expires_at": _compute_expires_at(expires_in, data.get("expires_at")),
            "auth_mode": "supabase",
        }

    user = db.select_one("local_users", email=email)
    if not user or not verify_password(password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = _create_local_token(user["id"], user["email"], user.get("full_name", ""), kind="access", days=7)
    refresh_token = _create_local_token(user["id"], user["email"], user.get("full_name", ""), kind="refresh", days=30)
    return {
        "user": {"id": user["id"], "email": user["email"], "full_name": user.get("full_name", "")},
        "access_token": token,
        "refresh_token": refresh_token,
        "expires_in": 7 * 86400,
        "expires_at": _compute_expires_at(7 * 86400),
        "auth_mode": "local",
    }


async def refresh_user_session(refresh_token: str) -> Dict[str, Any]:
    rt = (refresh_token or "").strip()
    if not rt:
        raise AuthFlowError(status_code=401, detail="Session expired. Please sign in again.", code="refresh_token_invalid")

    if settings.supabase_configured:
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    f"{settings.SUPABASE_URL}/auth/v1/token?grant_type=refresh_token",
                    headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                    json={"refresh_token": rt},
                )
        except (httpx.TimeoutException, httpx.ConnectError):
            raise HTTPException(
                status_code=503,
                detail="Authentication service temporarily unreachable. Your session was preserved.",
            )

        if resp.status_code >= 500:
            raise HTTPException(
                status_code=503,
                detail="Authentication service temporarily unavailable. Your session was preserved.",
            )

        data = resp.json() if resp.content else {}
        if resp.status_code >= 400 or not data.get("access_token"):
            raise AuthFlowError(
                status_code=401,
                detail="Session expired or revoked. Please sign in again.",
                code="refresh_token_invalid",
            )

        user_obj = data.get("user") or {}
        user_id = user_obj.get("id", "")
        email = user_obj.get("email", "")
        full_name = (user_obj.get("user_metadata") or {}).get("full_name", "")
        if user_id and email:
            _ensure_user_records(user_id, email, full_name)
        expires_in = data.get("expires_in")
        return {
            "user": {"id": user_id, "email": email, "full_name": full_name},
            "access_token": data.get("access_token"),
            "refresh_token": data.get("refresh_token") or rt,
            "expires_in": expires_in,
            "expires_at": _compute_expires_at(expires_in, data.get("expires_at")),
            "auth_mode": "supabase",
        }

    # Local fallback mode refresh
    try:
        payload = jwt.decode(rt, settings.get_jwt_secret(), algorithms=["HS256"])
        if payload.get("provider") == "local" and payload.get("sub"):
            uid = payload["sub"]
            email = payload.get("email", "")
            full_name = payload.get("full_name", "")
            return {
                "user": {"id": uid, "email": email, "full_name": full_name},
                "access_token": _create_local_token(uid, email, full_name, kind="access", days=7),
                "refresh_token": _create_local_token(uid, email, full_name, kind="refresh", days=30),
                "expires_in": 7 * 86400,
                "expires_at": _compute_expires_at(7 * 86400),
                "auth_mode": "local",
            }
    except jwt.InvalidTokenError:
        pass
    raise AuthFlowError(status_code=401, detail="Session expired or invalid. Please sign in again.", code="refresh_token_invalid")


async def verify_email_callback(
    token_hash: Optional[str] = None,
    verify_type: Optional[str] = "signup",
    code: Optional[str] = None,
    access_token: Optional[str] = None,
    refresh_token: Optional[str] = None,
) -> Dict[str, Any]:
    if not settings.supabase_configured:
        return {"verified": True, "message": "Local account verification complete."}

    if token_hash:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"{settings.SUPABASE_URL}/auth/v1/verify",
                    headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                    json={"token_hash": token_hash.strip(), "type": (verify_type or "signup").strip()},
                )
        except (httpx.TimeoutException, httpx.ConnectError):
            raise HTTPException(status_code=503, detail="Verification service timed out. Please refresh to retry.")

        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            raise _map_supabase_auth_error(resp.status_code, data, default_msg="Invalid or expired verification link.")

        user_obj = data.get("user") or {}
        uid = user_obj.get("id", "")
        email = user_obj.get("email", "")
        full_name = (user_obj.get("user_metadata") or {}).get("full_name", "")
        _ensure_user_records(uid, email, full_name)
        expires_in = data.get("expires_in")
        return {
            "verified": True,
            "user": {"id": uid, "email": email, "full_name": full_name} if uid else None,
            "access_token": data.get("access_token"),
            "refresh_token": data.get("refresh_token"),
            "expires_in": expires_in,
            "expires_at": _compute_expires_at(expires_in, data.get("expires_at")),
            "message": "Your email is verified!",
        }

    if access_token:
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.get(
                    f"{settings.SUPABASE_URL}/auth/v1/user",
                    headers={
                        "apikey": settings.SUPABASE_ANON_KEY,
                        "Authorization": f"Bearer {access_token.strip()}",
                    },
                )
        except (httpx.TimeoutException, httpx.ConnectError):
            raise HTTPException(status_code=503, detail="Verification check temporarily unavailable. Please retry.")

        if resp.status_code >= 400:
            data = resp.json() if resp.content else {}
            raise _map_supabase_auth_error(resp.status_code, data, default_msg="Verification session expired or invalid.")

        u = resp.json()
        uid = u.get("id", "")
        email = u.get("email", "")
        full_name = (u.get("user_metadata") or {}).get("full_name", "")
        _ensure_user_records(uid, email, full_name)
        return {
            "verified": True,
            "user": {"id": uid, "email": email, "full_name": full_name},
            "access_token": access_token.strip(),
            "refresh_token": (refresh_token or "").strip() or None,
            "expires_in": 3600,
            "expires_at": _compute_expires_at(3600),
            "message": "Your email is verified!",
        }

    if code:
        raise AuthFlowError(
            status_code=400,
            detail="Please open the verification link directly or sign in with your email and password if already verified.",
            code="pkce_verifier_missing",
        )

    raise AuthFlowError(
        status_code=400,
        detail="Missing verification token parameters. Please click the complete link from your email or request a new link below.",
        code="verification_link_invalid",
    )


async def verify_token(token: str) -> Dict[str, Any]:
    # 1. Try local JWT first
    try:
        payload = jwt.decode(token, settings.get_jwt_secret(), algorithms=["HS256"])
        if payload.get("provider") == "local" and payload.get("sub"):
            return {
                "id": payload["sub"],
                "email": payload.get("email", ""),
                "full_name": payload.get("full_name", ""),
            }
    except jwt.InvalidTokenError:
        pass

    # 2. If Supabase configured, verify with Supabase Auth /auth/v1/user
    if settings.supabase_configured:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(
                    f"{settings.SUPABASE_URL}/auth/v1/user",
                    headers={
                        "apikey": settings.SUPABASE_ANON_KEY,
                        "Authorization": f"Bearer {token}",
                    },
                )
                if resp.status_code == 200:
                    u = resp.json()
                    return {
                        "id": u["id"],
                        "email": u.get("email", ""),
                        "full_name": (u.get("user_metadata") or {}).get("full_name", ""),
                    }
                if resp.status_code >= 500:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Authentication check temporarily unavailable.",
                    )
        except HTTPException:
            raise
        except (httpx.TimeoutException, httpx.ConnectError):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Temporary network error verifying session. Please retry.",
            )
        except Exception:
            pass

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Session expired or invalid. Please log in again.",
    )


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> Dict[str, Any]:
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please log in.",
        )
    return await verify_token(credentials.credentials)
