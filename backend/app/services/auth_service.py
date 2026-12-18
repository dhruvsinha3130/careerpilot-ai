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


def _create_local_token(user_id: str, email: str, full_name: str = "") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "full_name": full_name,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=7)).timestamp()),
        "provider": "local",
    }
    return jwt.encode(payload, settings.get_jwt_secret(), algorithm="HS256")


async def register_user(email: str, password: str, full_name: str = "") -> Dict[str, Any]:
    email = email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")

    # If Supabase is configured, register via Supabase Auth
    if settings.supabase_configured:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(
                f"{settings.SUPABASE_URL}/auth/v1/signup",
                headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                json={"email": email, "password": password, "data": {"full_name": full_name}},
            )
            data = resp.json()
            if resp.status_code >= 400:
                msg = data.get("msg") or data.get("error_description") or data.get("error") or "Signup failed"
                raise HTTPException(status_code=400, detail=msg)
            user_obj = data.get("user") or data
            user_id = user_obj.get("id")
            access_token = data.get("access_token")
            if user_id:
                db.upsert("profiles", {"id": user_id, "email": email, "full_name": full_name, "updated_at": utc_now()})
                db.upsert("job_preferences", {"user_id": user_id, "updated_at": utc_now()}, conflict_cols=["user_id"])
            return {
                "user": {"id": user_id, "email": email, "full_name": full_name},
                "access_token": access_token,
                "requires_email_confirmation": access_token is None,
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
    token = _create_local_token(user_id, email, full_name)
    return {
        "user": {"id": user_id, "email": email, "full_name": full_name},
        "access_token": token,
        "requires_email_confirmation": False,
        "auth_mode": "local",
    }


async def login_user(email: str, password: str) -> Dict[str, Any]:
    email = email.strip().lower()
    if settings.supabase_configured:
        async with httpx.AsyncClient(timeout=12.0) as client:
            resp = await client.post(
                f"{settings.SUPABASE_URL}/auth/v1/token?grant_type=password",
                headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                json={"email": email, "password": password},
            )
            data = resp.json()
            if resp.status_code >= 400:
                msg = data.get("error_description") or data.get("msg") or "Invalid email or password"
                raise HTTPException(status_code=401, detail=msg)
            user_obj = data.get("user") or data
            user_id = user_obj.get("id")
            full_name = (user_obj.get("user_metadata") or {}).get("full_name", "")
            if user_id:
                existing_profile = db.select_one("profiles", id=user_id)
                if not existing_profile:
                    db.upsert("profiles", {"id": user_id, "email": email, "full_name": full_name, "updated_at": utc_now()})
                    db.upsert("job_preferences", {"user_id": user_id, "updated_at": utc_now()}, conflict_cols=["user_id"])
            return {
                "user": {"id": user_id, "email": email, "full_name": full_name},
                "access_token": data.get("access_token"),
                "auth_mode": "supabase",
            }

    user = db.select_one("local_users", email=email)
    if not user or not verify_password(password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = _create_local_token(user["id"], user["email"], user.get("full_name", ""))
    return {
        "user": {"id": user["id"], "email": user["email"], "full_name": user.get("full_name", "")},
        "access_token": token,
        "auth_mode": "local",
    }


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

