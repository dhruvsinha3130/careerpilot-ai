import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, urlparse
import httpx
import jwt

from ..config import settings
from ..database import db, utc_now

LINKEDIN_CFG_TAG = "__LINKEDIN_CFG__"
LINKEDIN_SCOPES = "openid profile email"


def _get_row(user_id: str, saved_rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    rows = saved_rows if saved_rows is not None else db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == LINKEDIN_CFG_TAG), None)
    return row or {}


def _get_linkedin_creds(user_id: str, row: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    f = ((row if row is not None else _get_row(user_id)).get("filters") or {})
    return {
        "client_id": (f.get("client_id") or settings.LINKEDIN_CLIENT_ID or "").strip(),
        "client_secret": (f.get("client_secret") or settings.LINKEDIN_CLIENT_SECRET or "").strip(),
        "redirect_uri": settings.LINKEDIN_REDIRECT_URI,
    }


def _upsert_cfg(user_id: str, filters: Dict[str, Any], source_status: Dict[str, Any] = None) -> None:
    row = _get_row(user_id)
    merged_status = dict(row.get("source_status") or {})
    if source_status:
        merged_status.update(source_status)
    db.upsert(
        "saved_searches",
        {
            "id": row["id"] if row else str(uuid.uuid4()),
            "user_id": user_id,
            "query": LINKEDIN_CFG_TAG,
            "filters": filters,
            "source_status": merged_status,
            "results_count": 0,
            "created_at": row.get("created_at") if row else utc_now(),
        },
    )


def save_linkedin_app_creds(user_id: str, client_id: str = "", client_secret: str = "") -> Dict[str, Any]:
    row = _get_row(user_id)
    f = dict(row.get("filters") or {})
    if client_id.strip():
        f["client_id"] = client_id.strip()
    if client_secret.strip() and "..." not in client_secret and set(client_secret.strip()) != {"*"}:
        f["client_secret"] = client_secret.strip()
    _upsert_cfg(user_id, f)
    return get_linkedin_connectivity_status(user_id)


def get_saved_search_urls(user_id: str) -> List[str]:
    f = (_get_row(user_id).get("filters") or {})
    urls = f.get("saved_search_urls") or []
    return [str(u).strip() for u in urls if str(u).strip()]


def save_saved_search_urls(user_id: str, urls: List[str]) -> Dict[str, Any]:
    row = _get_row(user_id)
    f = dict(row.get("filters") or {})
    clean_urls: List[str] = []
    seen = set()
    for raw in urls or []:
        u = str(raw or "").strip()
        if not u:
            continue
        parsed = urlparse(u)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid saved search URL: {u}")
        if u not in seen:
            seen.add(u)
            clean_urls.append(u)
    f["saved_search_urls"] = clean_urls[:20]
    _upsert_cfg(user_id, f)
    return get_linkedin_connectivity_status(user_id)


def record_linkedin_sync_status(user_id: str, ok: bool, error: str = "") -> None:
    row = _get_row(user_id)
    f = dict(row.get("filters") or {})
    status = dict(row.get("source_status") or {})
    errors = list(status.get("connection_errors") or [])
    if ok:
        status["last_successful_sync"] = utc_now()
    if error:
        errors.append(f"{utc_now()[:19]}: {error[:220]}")
        status["connection_errors"] = errors[-5:]
    elif ok:
        status["connection_errors"] = []
    _upsert_cfg(user_id, f, status)


def get_linkedin_auth_url(user_id: str) -> str:
    creds = _get_linkedin_creds(user_id)
    if not creds["client_id"] or not creds["client_secret"]:
        raise ValueError("LinkedIn OAuth Client ID and Client Secret are not configured yet.")
    if not creds["redirect_uri"]:
        raise ValueError("LINKEDIN_REDIRECT_URI environment variable is not configured on the backend.")
    state = jwt.encode({"sub": user_id, "provider": "linkedin"}, settings.get_jwt_secret(), algorithm="HS256")
    params = {
        "response_type": "code",
        "client_id": creds["client_id"],
        "redirect_uri": creds["redirect_uri"],
        "state": state,
        "scope": LINKEDIN_SCOPES,
    }
    return f"https://www.linkedin.com/oauth/v2/authorization?{urlencode(params)}"


async def handle_linkedin_callback(code: str, state: str) -> Dict[str, Any]:
    payload = jwt.decode(state, settings.get_jwt_secret(), algorithms=["HS256"])
    user_id = payload["sub"]
    creds = _get_linkedin_creds(user_id)
    async with httpx.AsyncClient(timeout=15.0) as client:
        tok_r = await client.post(
            "https://www.linkedin.com/oauth/v2/accessToken",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": creds["redirect_uri"],
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if tok_r.status_code >= 400:
            raise ValueError(f"LinkedIn token exchange failed: {tok_r.text}")
        tokens = tok_r.json()
        prof_r = await client.get(
            "https://api.linkedin.com/v2/userinfo",
            headers={"Authorization": f"Bearer {tokens.get('access_token', '')}"},
        )
        prof = prof_r.json() if prof_r.status_code == 200 else {}

    row = _get_row(user_id)
    f = dict(row.get("filters") or {})
    f["access_token"] = tokens.get("access_token", "")
    f["profile"] = {
        "name": prof.get("name", ""),
        "email": prof.get("email", ""),
        "sub": prof.get("sub", ""),
    }
    db.upsert(
        "saved_searches",
        {
            "id": row["id"] if row else str(uuid.uuid4()),
            "user_id": user_id,
            "query": LINKEDIN_CFG_TAG,
            "filters": f,
            "source_status": {"authenticated_at": utc_now()},
            "results_count": 0,
            "created_at": utc_now(),
        },
    )
    return {"user_id": user_id, "profile": f["profile"]}


async def test_linkedin_connection(user_id: str) -> Dict[str, Any]:
    row = _get_row(user_id)
    f = row.get("filters") or {}
    token = f.get("access_token") or ""
    if not token:
        return {"ok": False, "error": "LinkedIn account is not authenticated yet (official OAuth openid/profile/email required)."}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(
                "https://api.linkedin.com/v2/userinfo",
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code == 200:
                d = r.json()
                record_linkedin_sync_status(user_id, ok=True)
                return {"ok": True, "message": f"Authenticated LinkedIn profile ({d.get('name', d.get('email', 'member'))}). Note: OAuth covers identity only; job/feed search uses permitted public sources & Gmail job alerts."}
            err_msg = f"LinkedIn token returned HTTP {r.status_code}. Please reconnect."
            record_linkedin_sync_status(user_id, ok=False, error=err_msg)
            return {"ok": False, "error": err_msg}
    except Exception as exc:
        record_linkedin_sync_status(user_id, ok=False, error=str(exc))
        return {"ok": False, "error": str(exc)}


def disconnect_linkedin(user_id: str) -> None:
    row = _get_row(user_id)
    if not row:
        return
    f = dict(row.get("filters") or {})
    f["access_token"] = ""
    f["profile"] = {}
    db.upsert("saved_searches", {**row, "filters": f})


def get_linkedin_connectivity_status(
    user_id: str,
    saved_rows: Optional[List[Dict[str, Any]]] = None,
    user_settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    row = _get_row(user_id, saved_rows=saved_rows)
    f = row.get("filters") or {}
    source_status = row.get("source_status") or {}
    creds = _get_linkedin_creds(user_id, row=row)
    oauth_configured = bool(creds["client_id"] and creds["client_secret"])
    has_token = bool(f.get("access_token"))
    prof = f.get("profile") or {}
    profile_ok = has_token and bool(prof.get("name") or prof.get("sub"))
    us = user_settings if user_settings is not None else db.get_user_settings_raw(user_id)
    gmail_ok = bool(us.get("gmail_email"))
    saved_urls = [str(u).strip() for u in (f.get("saved_search_urls") or []) if str(u).strip()]

    if has_token:
        auth_status = "Connected (OAuth2 openid/profile/email)"
    elif oauth_configured:
        auth_status = "App configured (awaiting user OAuth sign-in)"
    else:
        auth_status = "Not configured"

    permission_restrictions = [
        "LinkedIn Member Feed API is restricted: personal LinkedIn home feed cannot be read automatically.",
        "LinkedIn Partner Jobs API is restricted: direct discovery uses LinkedIn Public Guest Feed (rate-limited) + Gmail Job Alerts + Saved Search URLs.",
        "Zero password collection, zero cookie extraction, zero CAPTCHA/MFA bypass.",
    ]
    connection_errors = list(source_status.get("connection_errors") or [])

    return {
        "oauth_app_configured": oauth_configured,
        "linkedin_account_authenticated": has_token,
        "linkedin_member_name": prof.get("name", ""),
        "profile_access_authorized": profile_ok,
        "job_discovery_available": "Public guest feed only (LinkedIn Partner Jobs API restricted)",
        "public_post_discovery_available": "Blocked by LinkedIn Member Feed API restriction — automated via public HN Hiring, GitHub Hiring, News RSS & Saved Search URLs",
        "job_alert_email_connected": gmail_ok,
        # Priority 1 explicit 9-field LinkedIn Connection Dashboard
        "account_connected": has_token,
        "authentication_status": auth_status,
        "profile_access": f"Authorized ({prof.get('name', 'member')})" if profile_ok else "Not authorized",
        "job_discovery_access": "LinkedIn Public Guest Feed + Gmail Job Alerts + Saved Search URLs",
        "public_post_discovery_access": "HN Hiring, GitHub Hiring, News RSS & Saved Search Feeds (LinkedIn personal feed restricted)",
        "feed_access_permission": "Restricted by LinkedIn API permissions (OAuth grants identity scopes only)",
        "last_successful_sync": source_status.get("last_successful_sync") or source_status.get("authenticated_at") or "",
        "permission_restrictions": permission_restrictions,
        "connection_errors": connection_errors,
        "saved_search_urls": saved_urls,
        "search_provider_connected": [
            "Remotive",
            "Arbeitnow",
            "Jobicy",
            "RemoteOK",
            "Himalayas",
            "Greenhouse Career Pages",
            "Lever Career Pages",
            "LinkedIn Guest Feed (Rate-Limited)",
            "HN Hiring Signals",
            "GitHub Hiring Signals",
            "Google News Hiring RSS",
        ] + (["Saved Search Feeds"] if saved_urls else []),
    }

