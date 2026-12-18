import base64
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
import httpx
import jwt

from ..config import settings
from ..database import db, utc_now

GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly "
    "https://www.googleapis.com/auth/gmail.compose "
    "https://www.googleapis.com/auth/gmail.send "
    "https://www.googleapis.com/auth/userinfo.email"
)


def _get_google_creds(user_id: str) -> Dict[str, str]:
    s = db.get_user_settings_raw(user_id)
    return {
        "client_id": (s.get("google_client_id") or settings.GOOGLE_CLIENT_ID or "").strip(),
        "client_secret": (s.get("google_client_secret") or settings.GOOGLE_CLIENT_SECRET or "").strip(),
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
    }


def get_gmail_auth_url(user_id: str) -> str:
    creds = _get_google_creds(user_id)
    if not creds["client_id"] or not creds["client_secret"]:
        raise ValueError("Google OAuth Client ID and Client Secret must be configured in Settings first.")
    if not creds["redirect_uri"]:
        raise ValueError("GOOGLE_REDIRECT_URI environment variable is not configured on the backend.")

    state = jwt.encode({"sub": user_id}, settings.get_jwt_secret(), algorithm="HS256")
    params = {
        "client_id": creds["client_id"],
        "redirect_uri": creds["redirect_uri"],
        "response_type": "code",
        "scope": GMAIL_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"


async def handle_gmail_callback(code: str, state: str) -> Dict[str, Any]:
    payload = jwt.decode(state, settings.get_jwt_secret(), algorithms=["HS256"])
    user_id = payload["sub"]
    creds = _get_google_creds(user_id)

    async with httpx.AsyncClient(timeout=15.0) as client:
        token_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
                "redirect_uri": creds["redirect_uri"],
                "grant_type": "authorization_code",
            },
        )
        if token_resp.status_code >= 400:
            raise ValueError(f"Google token exchange failed: {token_resp.text}")
        tokens = token_resp.json()

        profile_resp = await client.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        email = profile_resp.json().get("email", "") if profile_resp.status_code == 200 else ""

    existing = db.get_user_settings_raw(user_id)
    existing["user_id"] = user_id
    existing["gmail_tokens"] = tokens
    existing["gmail_email"] = email
    existing["updated_at"] = utc_now()
    db.upsert("user_settings", existing, conflict_cols=["user_id"])
    return {"user_id": user_id, "gmail_email": email}


async def _get_valid_access_token(user_id: str) -> str:
    s = db.get_user_settings_raw(user_id)
    tokens = s.get("gmail_tokens") or {}
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    if not access_token:
        raise ValueError("Gmail is not connected. Connect your Gmail account in Settings first.")

    # Test or refresh if needed
    async with httpx.AsyncClient(timeout=10.0) as client:
        test_r = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/profile",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if test_r.status_code == 200:
            return access_token

        if refresh_token:
            creds = _get_google_creds(user_id)
            ref_r = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": creds["client_id"],
                    "client_secret": creds["client_secret"],
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
            if ref_r.status_code == 200:
                new_tokens = ref_r.json()
                tokens["access_token"] = new_tokens["access_token"]
                s["gmail_tokens"] = tokens
                s["updated_at"] = utc_now()
                db.upsert("user_settings", s, conflict_cols=["user_id"])
                return tokens["access_token"]

    raise ValueError("Gmail session expired. Please reconnect Gmail in Settings.")


def _build_raw_message(
    to_email: str,
    subject: str,
    body: str,
    attachment_path: Optional[str] = None,
) -> str:
    att_bytes = db.read_file_bytes(attachment_path or "") if attachment_path else None
    if att_bytes:
        msg = MIMEMultipart()
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain", "utf-8"))
        fname = Path(attachment_path.replace("sb://", "")).name if attachment_path else "resume.pdf"
        part = MIMEApplication(att_bytes, Name=fname)
        part["Content-Disposition"] = f'attachment; filename="{fname}"'
        msg.attach(part)
    else:
        msg = MIMEText(body, "plain", "utf-8")
        msg["To"] = to_email
        msg["Subject"] = subject
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")


async def test_gmail_connection(user_id: str) -> Dict[str, Any]:
    try:
        token = await _get_valid_access_token(user_id)
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(
                "https://gmail.googleapis.com/gmail/v1/users/me/profile",
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code == 200:
                data = r.json()
                return {
                    "ok": True,
                    "email": data.get("emailAddress", ""),
                    "message": f"Gmail connected and authorized ({data.get('emailAddress', '')}).",
                }
            return {"ok": False, "error": f"Gmail API returned HTTP {r.status_code}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def disconnect_gmail(user_id: str) -> None:
    s = db.get_user_settings_raw(user_id)
    s["user_id"] = user_id
    s["gmail_tokens"] = {}
    s["gmail_email"] = ""
    s["updated_at"] = utc_now()
    db.upsert("user_settings", s, conflict_cols=["user_id"])


async def create_gmail_draft(
    user_id: str,
    to_email: str,
    subject: str,
    body: str,
    attachment_path: Optional[str] = None,
) -> Dict[str, Any]:
    token = await _get_valid_access_token(user_id)
    raw = _build_raw_message(to_email, subject, body, attachment_path)
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"message": {"raw": raw}},
        )
        if resp.status_code >= 400:
            raise ValueError(f"Failed to create Gmail draft: {resp.text}")
        return resp.json()


async def send_gmail_message(
    user_id: str,
    to_email: str,
    subject: str,
    body: str,
    draft_id: Optional[str] = None,
    attachment_path: Optional[str] = None,
) -> Dict[str, Any]:
    token = await _get_valid_access_token(user_id)
    raw = _build_raw_message(to_email, subject, body, attachment_path)
    async with httpx.AsyncClient(timeout=15.0) as client:
        if draft_id:
            # Update draft then send, or send directly
            resp = await client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"raw": raw},
            )
        else:
            resp = await client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"raw": raw},
            )
        if resp.status_code >= 400:
            raise ValueError(f"Failed to send Gmail message: {resp.text}")
        return resp.json()


def _decode_b64url(data: str) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _extract_payload_bodies(payload: Dict[str, Any]) -> Dict[str, str]:
    text_parts: List[str] = []
    html_parts: List[str] = []

    def _walk(part: Dict[str, Any]) -> None:
        mime = (part.get("mimeType") or "").lower()
        body_data = (part.get("body") or {}).get("data") or ""
        if body_data:
            decoded = _decode_b64url(body_data)
            if "text/html" in mime:
                html_parts.append(decoded)
            elif "text/plain" in mime or not mime:
                text_parts.append(decoded)
        for sub in part.get("parts") or []:
            _walk(sub)

    if payload:
        _walk(payload)
    return {
        "text_body": "\n".join(text_parts).strip(),
        "html_body": "\n".join(html_parts).strip(),
    }


async def list_gmail_labels(user_id: str) -> List[Dict[str, str]]:
    token = await _get_valid_access_token(user_id)
    async with httpx.AsyncClient(timeout=12.0) as client:
        resp = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/labels",
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code == 403:
            raise ValueError("Gmail read permission is required. Reconnect Gmail in Settings to grant read-only job alert access.")
        if resp.status_code >= 400:
            raise ValueError(f"Failed to list Gmail labels: {resp.text}")
        labels = resp.json().get("labels") or []
        return [
            {"id": lbl.get("id", ""), "name": lbl.get("name", ""), "type": lbl.get("type", "")}
            for lbl in labels
            if lbl.get("id") and lbl.get("name")
        ]


async def fetch_gmail_messages(
    user_id: str,
    query: str,
    label_id: Optional[str] = None,
    max_results: int = 15,
) -> List[Dict[str, Any]]:
    token = await _get_valid_access_token(user_id)
    params: List[Any] = [("q", query), ("maxResults", min(max(1, max_results), 30))]
    if label_id and label_id.upper() != "ALL":
        params.append(("labelIds", label_id))

    async with httpx.AsyncClient(timeout=15.0) as client:
        list_resp = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers={"Authorization": f"Bearer {token}"},
            params=params,
        )
        if list_resp.status_code == 403:
            raise ValueError("Gmail read permission is not granted yet. Reconnect Gmail in Settings to enable job-alert monitoring.")
        if list_resp.status_code >= 400:
            raise ValueError(f"Gmail message search failed: {list_resp.text}")

        refs = list_resp.json().get("messages") or []
        results: List[Dict[str, Any]] = []
        for ref in refs:
            mid = ref.get("id")
            if not mid:
                continue
            msg_resp = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                headers={"Authorization": f"Bearer {token}"},
                params={"format": "full"},
            )
            if msg_resp.status_code != 200:
                continue
            data = msg_resp.json()
            payload = data.get("payload") or {}
            headers = {
                (h.get("name") or "").lower(): (h.get("value") or "")
                for h in (payload.get("headers") or [])
            }
            bodies = _extract_payload_bodies(payload)
            results.append(
                {
                    "id": mid,
                    "thread_id": data.get("threadId", ""),
                    "subject": headers.get("subject", ""),
                    "sender": headers.get("from", ""),
                    "date": headers.get("date", ""),
                    "snippet": data.get("snippet", ""),
                    "text_body": bodies["text_body"],
                    "html_body": bodies["html_body"],
                }
            )
        return results


async def send_alert_notification_email(
    user_id: str,
    subject: str,
    body_text: str,
    to_email: Optional[str] = None,
) -> Dict[str, Any]:
    s = db.get_user_settings_raw(user_id)
    recipient = (to_email or s.get("gmail_email") or "").strip()
    if not recipient:
        raise ValueError("No Gmail address connected for email notifications.")
    return await send_gmail_message(
        user_id=user_id,
        to_email=recipient,
        subject=subject,
        body=body_text,
    )

