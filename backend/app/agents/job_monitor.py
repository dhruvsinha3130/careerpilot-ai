import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
import httpx

from ..database import db, utc_now
from ..services import gmail_service
from ..services.linkedin_service import record_linkedin_sync_status
from .application_prep import generate_application_package
from .company_researcher import research_company_and_contacts
from .hr_radar import discover_hr_posts
from .job_alert_agent import ingest_gmail_job_alerts
from .job_hunter import _canonical_url, run_job_hunter
from .job_matcher import score_jobs_for_user
from .resume_customizer import customize_resume_for_job

logger = logging.getLogger(__name__)

MONITOR_QUERY_TAG = "__MONITOR__"
NOTIF_PREF_QUERY_TAG = "__NOTIF_PREF__"


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        return None


def _mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "*" * len(val)
    return f"{val[:4]}...{val[-4:]}"


def get_notification_prefs(user_id: str, include_secrets: bool = False) -> Dict[str, Any]:
    rows = db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == NOTIF_PREF_QUERY_TAG), None)
    f = (row or {}).get("filters") or {}
    token = f.get("telegram_bot_token") or ""
    prefs = {
        "notify_mode": f.get("notify_mode") or "high_match",
        "high_match_threshold": int(f.get("high_match_threshold") or 70),
        "in_app_enabled": bool(f.get("in_app_enabled", True)),
        "browser_enabled": bool(f.get("browser_enabled", True)),
        "email_enabled": bool(f.get("email_enabled", False)),
        "telegram_enabled": bool(f.get("telegram_enabled", False)),
        "telegram_chat_id": f.get("telegram_chat_id") or "",
        "has_telegram_token": bool(token),
        "telegram_bot_token_masked": _mask_secret(token),
        "gmail_alert_label": f.get("gmail_alert_label") or "INBOX",
        "last_digest_sent_at": (row or {}).get("source_status", {}).get("last_digest_sent_at", ""),
    }
    if include_secrets:
        prefs["telegram_bot_token"] = token
    return prefs


def save_notification_prefs(user_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    rows = db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == NOTIF_PREF_QUERY_TAG), None)
    existing_f = dict((row or {}).get("filters") or {})

    new_token = (payload.get("telegram_bot_token") or "").strip()
    if new_token and "..." not in new_token and not set(new_token) == {"*"}:
        existing_f["telegram_bot_token"] = new_token

    for k in (
        "notify_mode",
        "high_match_threshold",
        "in_app_enabled",
        "browser_enabled",
        "email_enabled",
        "telegram_enabled",
        "telegram_chat_id",
        "gmail_alert_label",
    ):
        if k in payload and payload[k] is not None:
            existing_f[k] = payload[k]

    rec = {
        "id": row["id"] if row else str(uuid.uuid4()),
        "user_id": user_id,
        "query": NOTIF_PREF_QUERY_TAG,
        "filters": existing_f,
        "source_status": (row or {}).get("source_status") or {},
        "results_count": 0,
        "created_at": utc_now(),
    }
    db.upsert("saved_searches", rec)
    return get_notification_prefs(user_id, include_secrets=False)


def _format_monitor_row(r: Dict[str, Any]) -> Dict[str, Any]:
    f = r.get("filters") or {}
    st = r.get("source_status") or {}
    return {
        "id": r["id"],
        "user_id": r["user_id"],
        "name": f.get("name") or f.get("role") or "Saved Job Monitor",
        "conversation_id": f.get("conversation_id") or "",
        "role": f.get("role") or "Python Developer",
        "skills": f.get("skills") or [],
        "location": f.get("location") or "India",
        "experience_level": f.get("experience_level") or "entry",
        "work_mode": f.get("work_mode") or "any",
        "employment_type": f.get("employment_type") or "full-time",
        "interval_minutes": int(f.get("interval_minutes") or 180),
        "hr_interval_minutes": int(f.get("hr_interval_minutes") or 300),
        "enabled": bool(f.get("enabled", True)),
        "auto_prepare": bool(f.get("auto_prepare", True)),
        "include_gmail_alerts": bool(f.get("include_gmail_alerts", True)),
        "include_hr_radar": bool(f.get("include_hr_radar", True)),
        "high_match_threshold": int(f.get("high_match_threshold") or 70),
        "last_run_at": st.get("last_run_at") or "",
        "last_successful_sync": st.get("last_successful_sync") or st.get("last_run_at") or "",
        "last_hr_radar_at": st.get("last_hr_radar_at") or "",
        "last_new_count": int(st.get("last_new_count") or r.get("results_count") or 0),
        "last_hr_count": int(st.get("last_hr_count") or 0),
        "duplicate_count": int(st.get("duplicate_count") or 0),
        "failed_searches": st.get("failed_searches") or [],
        "last_error": st.get("last_error") or "",
        "last_sources": st.get("last_sources") or [],
        "created_at": r.get("created_at") or "",
    }


def list_monitor_profiles(user_id: str, saved_rows: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    rows = saved_rows if saved_rows is not None else db.select_all("saved_searches", user_id=user_id)
    monitors = [_format_monitor_row(r) for r in rows if r.get("query") == MONITOR_QUERY_TAG]
    monitors.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return monitors


def get_monitor_profile(user_id: str, monitor_id: str) -> Optional[Dict[str, Any]]:
    rows = db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("id") == monitor_id and r.get("query") == MONITOR_QUERY_TAG), None)
    return _format_monitor_row(row) if row else None


def upsert_monitor_profile(user_id: str, payload: Dict[str, Any], monitor_id: Optional[str] = None) -> Dict[str, Any]:
    rows = db.select_all("saved_searches", user_id=user_id)
    existing = next(
        (r for r in rows if r.get("id") == monitor_id and r.get("query") == MONITOR_QUERY_TAG),
        None,
    ) if monitor_id else None

    if not existing and payload.get("conversation_id"):
        existing = next(
            (
                r
                for r in rows
                if r.get("query") == MONITOR_QUERY_TAG
                and (r.get("filters") or {}).get("conversation_id") == payload["conversation_id"]
            ),
            None,
        )

    filters = dict((existing or {}).get("filters") or {})
    for key in (
        "name",
        "conversation_id",
        "role",
        "skills",
        "location",
        "experience_level",
        "work_mode",
        "employment_type",
        "interval_minutes",
        "hr_interval_minutes",
        "enabled",
        "auto_prepare",
        "include_gmail_alerts",
        "include_hr_radar",
        "high_match_threshold",
    ):
        if key in payload and payload[key] is not None:
            filters[key] = payload[key]

    filters["interval_minutes"] = max(5, min(1440, int(filters.get("interval_minutes") or 180)))
    filters["hr_interval_minutes"] = max(60, min(1440, int(filters.get("hr_interval_minutes") or 300)))
    filters.setdefault("enabled", True)
    filters.setdefault("auto_prepare", True)
    filters.setdefault("include_gmail_alerts", True)
    filters.setdefault("include_hr_radar", True)
    filters.setdefault("high_match_threshold", 70)

    rec = {
        "id": existing["id"] if existing else (monitor_id or str(uuid.uuid4())),
        "user_id": user_id,
        "query": MONITOR_QUERY_TAG,
        "filters": filters,
        "source_status": (existing or {}).get("source_status") or payload.get("initial_source_status") or {},
        "results_count": (existing or {}).get("results_count") or 0,
        "created_at": (existing or {}).get("created_at") or utc_now(),
    }
    saved = db.upsert("saved_searches", rec)
    return _format_monitor_row(saved)


def delete_monitor_profile(user_id: str, monitor_id: str) -> bool:
    row = get_monitor_profile(user_id, monitor_id)
    if not row:
        return False
    return db.delete_by_id("saved_searches", monitor_id, user_id)


async def _send_telegram_message(bot_token: str, chat_id: str, text: str) -> Dict[str, Any]:
    if not bot_token or not chat_id:
        return {"ok": False, "error": "Telegram bot token or chat ID missing."}
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url, json={"chat_id": chat_id, "text": text[:3900], "disable_web_page_preview": True})
            if r.status_code == 200:
                return {"ok": True}
            return {"ok": False, "error": f"Telegram HTTP {r.status_code}: {r.text[:200]}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _format_job_alert_message(job: Dict[str, Any]) -> str:
    mb = job.get("match_breakdown") or {}
    v2 = mb.get("v2_meta") or {}
    rec_info = v2.get("discovered_recruiter") or {}
    hr_name = v2.get("linked_hr_author") or rec_info.get("name") or "See company research"
    hr_url = v2.get("linked_hr_url") or rec_info.get("linkedin_url") or "N/A"
    missing = ", ".join((job.get("missing_skills") or [])[:5]) or "None"
    skills = ", ".join((job.get("matching_skills") or job.get("required_skills") or [])[:6]) or "See job description"
    rec_action = "Apply + HR Outreach" if v2.get("linked_hr_post_id") else ("Apply First" if job.get("application_url") else "Research HR First")
    return (
        f"Title: {job.get('title', '')} | Company: {job.get('company', '')} | HR: {hr_name}\n"
        f"Location: {job.get('location') or 'Unspecified'} ({job.get('work_mode') or 'Any'}) | "
        f"Posted: {job.get('posted_date') or 'Recent'} | Exp: {job.get('experience_required') or 'See JD'}\n"
        f"Match Score: {job.get('match_score', 0)}% | Why: {job.get('why_suitable') or skills}\n"
        f"Missing Skills: {missing}\n"
        f"Original Post URL: {v2.get('linked_hr_url') or 'N/A'} | HR Profile: {hr_url}\n"
        f"Official Application URL: {job.get('application_url', '')} | Recommended Action: {rec_action}"
    )


def ensure_default_monitor_for_conversation(
    user_id: str,
    conversation_id: Optional[str] = None,
    prefs: Optional[Dict[str, Any]] = None,
    auto_enable: bool = False,
) -> Dict[str, Any]:
    existing = list_monitor_profiles(user_id)
    conv_id = conversation_id or ""
    found = next((m for m in existing if (m.get("conversation_id") or "") == conv_id), None)
    if found:
        return found
    p = prefs or db.select_one("job_preferences", user_id=user_id) or {}
    roles = p.get("target_roles") or ["Python Developer"]
    locs = p.get("preferred_locations") or ["India"]
    return upsert_monitor_profile(
        user_id,
        {
            "name": f"{roles[0]} Monitor",
            "conversation_id": conv_id,
            "role": roles[0],
            "skills": p.get("skills") or [],
            "location": locs[0],
            "experience_level": p.get("experience_level") or "fresher",
            "work_mode": p.get("work_mode") or "any",
            "employment_type": p.get("employment_type") or "full-time",
            "interval_minutes": 180,
            "hr_interval_minutes": 300,
            "enabled": auto_enable,
            "auto_prepare": False,
            "include_gmail_alerts": True,
            "include_hr_radar": False,
            "high_match_threshold": 70,
            "initial_source_status": {"last_run_at": utc_now()},
        },
    )


async def dispatch_job_notifications(
    user_id: str,
    jobs: List[Dict[str, Any]],
    conversation_id: str = "",
) -> Dict[str, Any]:
    prefs = get_notification_prefs(user_id, include_secrets=True)
    mode = prefs.get("notify_mode") or "high_match"
    threshold = int(prefs.get("high_match_threshold") or 70)

    candidates = jobs
    if mode == "high_match":
        candidates = [j for j in jobs if int(j.get("match_score") or 0) >= threshold]

    if not candidates:
        return {"in_app": 0, "email": 0, "telegram": 0, "skipped_reason": "No jobs met notification threshold."}

    existing_notifs = db.select_all("notifications", user_id=user_id)
    seen_urls = {
        _canonical_url(n.get("action_url", ""))
        for n in existing_notifs
        if n.get("action_url") and _canonical_url(n.get("action_url", "")).startswith("http")
    }
    seen_titles = {(n.get("title") or "").lower() for n in existing_notifs}

    fresh_jobs: List[Dict[str, Any]] = []
    for j in candidates:
        url = j.get("application_url") or ""
        canon = _canonical_url(url)
        notif_title = f"New {j.get('match_score', 0)}% Match: {j.get('title', '')} @ {j.get('company', '')}"
        if (canon and canon in seen_urls) or notif_title.lower() in seen_titles:
            continue
        if canon:
            seen_urls.add(canon)
        seen_titles.add(notif_title.lower())
        fresh_jobs.append(j)

    if not fresh_jobs:
        return {"in_app": 0, "email": 0, "telegram": 0, "skipped_reason": "Already notified for these jobs."}

    created_notifs: List[Dict[str, Any]] = []
    if prefs.get("in_app_enabled", True):
        if mode == "daily_digest" and len(fresh_jobs) > 1:
            summary_lines = [
                f"• {j.get('title')} at {j.get('company')} ({j.get('match_score', 0)}%) — {j.get('application_url', '')}"
                for j in fresh_jobs[:10]
            ]
            row = db.upsert(
                "notifications",
                {
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "title": f"Daily Job Digest: {len(fresh_jobs)} new matching roles",
                    "message": "\n".join(summary_lines),
                    "kind": "job_alert_digest",
                    "read": False,
                    "action_url": fresh_jobs[0].get("application_url") or "/",
                    "created_at": utc_now(),
                },
            )
            created_notifs.append(row)
        else:
            for j in fresh_jobs[:8]:
                row = db.upsert(
                    "notifications",
                    {
                        "id": str(uuid.uuid4()),
                        "user_id": user_id,
                        "title": f"New {j.get('match_score', 0)}% Match: {j.get('title', '')} @ {j.get('company', '')}",
                        "message": _format_job_alert_message(j),
                        "kind": "job_alert",
                        "read": False,
                        "action_url": j.get("application_url") or "/",
                        "created_at": utc_now(),
                    },
                )
                created_notifs.append(row)

    email_sent = 0
    if prefs.get("email_enabled"):
        try:
            body = "CareerPilot AI discovered new matching job opportunities:\n\n" + "\n\n---\n\n".join(
                _format_job_alert_message(j) for j in fresh_jobs[:8]
            )
            subj = f"CareerPilot Alert: {len(fresh_jobs)} new job match(es) — top {fresh_jobs[0].get('match_score', 0)}%"
            await gmail_service.send_alert_notification_email(user_id=user_id, subject=subj, body_text=body)
            email_sent = 1
        except Exception as exc:
            logger.debug("Email alert skipped/failed for %s: %s", user_id, exc)

    telegram_sent = 0
    if prefs.get("telegram_enabled") and prefs.get("telegram_bot_token") and prefs.get("telegram_chat_id"):
        msg = f"CareerPilot AI — {len(fresh_jobs)} New Job Match(es):\n\n" + "\n\n".join(
            _format_job_alert_message(j) for j in fresh_jobs[:5]
        )
        t_res = await _send_telegram_message(prefs["telegram_bot_token"], prefs["telegram_chat_id"], msg)
        if t_res.get("ok"):
            telegram_sent = 1

    return {
        "in_app": len(created_notifs),
        "email": email_sent,
        "telegram": telegram_sent,
        "notifications": created_notifs,
    }


async def run_monitor_cycle(user_id: str, monitor_id: str) -> Dict[str, Any]:
    profile = get_monitor_profile(user_id, monitor_id)
    if not profile:
        raise ValueError("Monitoring profile not found.")

    conv_id = profile.get("conversation_id") or ""
    prefs_override = {
        "target_roles": [profile.get("role") or "Python Developer"],
        "skills": profile.get("skills") or [],
        "preferred_locations": [profile.get("location") or "India"],
        "experience_level": profile.get("experience_level") or "entry",
        "work_mode": profile.get("work_mode") or "any",
        "employment_type": profile.get("employment_type") or "full-time",
    }

    before_ids = {j["id"] for j in db.select_all("jobs", user_id=user_id)}
    incremental_days = 7 if profile.get("last_run_at") else 14
    source_statuses: List[Dict[str, Any]] = []
    errors: List[str] = []
    failed_searches: List[str] = []
    dup_count = 0

    for attempt in range(2):
        try:
            hunter_res = await run_job_hunter(
                user_id=user_id,
                role=profile.get("role") or "Python Developer",
                skills=profile.get("skills") or [],
                location=profile.get("location") or "India",
                experience_level=profile.get("experience_level") or "fresher",
                work_mode=profile.get("work_mode") or "any",
                employment_type=profile.get("employment_type") or "full-time",
                limit=30,
                conversation_id=conv_id or None,
                posted_within_days=incremental_days,
            )
            source_statuses.extend(hunter_res.get("source_statuses") or [])
            dup_count += int(hunter_res.get("duplicates_flagged") or 0)
            for ss in hunter_res.get("source_statuses") or []:
                if ss.get("status") not in ("connected", "ok", "no_results"):
                    failed_searches.append(f"{ss.get('source')}: {ss.get('status')}")
            break
        except Exception as exc:
            if attempt == 0:
                await asyncio.sleep(1.5)
                continue
            errors.append(f"Job hunter error: {exc}")
            failed_searches.append(f"Job hunter: {exc}")

    # Automated HR Radar periodic discovery (default every 4-6h or when not run yet)
    hr_posts_count = 0
    new_hr_ts = profile.get("last_hr_radar_at") or ""
    if profile.get("include_hr_radar", True):
        last_hr_dt = _parse_iso(new_hr_ts)
        hr_due = (not last_hr_dt) or ((datetime.now(timezone.utc) - last_hr_dt) >= timedelta(minutes=int(profile.get("hr_interval_minutes") or 300)))
        if hr_due:
            for attempt in range(2):
                try:
                    hr_res = await discover_hr_posts(
                        user_id=user_id,
                        role_query=profile.get("role") or "",
                        location=profile.get("location") or "India",
                        limit=20,
                        conversation_id=conv_id or None,
                    )
                    hr_posts_count = hr_res.get("relevant_count", 0)
                    new_hr_ts = utc_now()
                    source_statuses.extend(hr_res.get("source_statuses") or [])
                    break
                except Exception as exc:
                    if attempt == 0:
                        await asyncio.sleep(1.5)
                        continue
                    errors.append(f"HR Radar error: {exc}")
                    failed_searches.append(f"HR Radar: {exc}")

    notif_prefs = get_notification_prefs(user_id)
    if profile.get("include_gmail_alerts"):
        user_settings = db.get_user_settings_raw(user_id)
        if user_settings.get("gmail_email"):
            try:
                alert_res = await ingest_gmail_job_alerts(
                    user_id=user_id,
                    label_id=notif_prefs.get("gmail_alert_label") or None,
                    max_emails=10,
                    conversation_id=conv_id or None,
                    preferences_override=prefs_override,
                )
                source_statuses.append(
                    {
                        "source": "Gmail Job Alerts",
                        "status": "ok",
                        "count": alert_res.get("discovered_count", 0),
                        "message": f"Scanned {alert_res.get('emails_scanned', 0)} alert email(s).",
                    }
                )
            except Exception as exc:
                source_statuses.append(
                    {"source": "Gmail Job Alerts", "status": "unavailable", "count": 0, "message": str(exc)}
                )

    all_jobs_after = db.select_all("jobs", user_id=user_id)
    new_jobs = [j for j in all_jobs_after if j["id"] not in before_ids]
    if new_jobs:
        new_jobs = await score_jobs_for_user(
            user_id,
            [j["id"] for j in new_jobs],
            preferences_override=prefs_override,
        )
        if conv_id:
            db.append_conv_state_ids(user_id, conv_id, "job_ids", [j["id"] for j in new_jobs])

    # Priority 6: Smart Application Readiness on high eligible matches when enabled
    prepared_ids: List[str] = []
    threshold = int(profile.get("high_match_threshold") or 70)
    if profile.get("auto_prepare") and new_jobs:
        top_matches = [
            j for j in new_jobs
            if int(j.get("match_score") or 0) >= threshold
            and not (j.get("match_breakdown") or {}).get("mandatory_eligibility_failed")
        ][:3]
        base_resume = None
        if conv_id:
            conv = db.get_conversation(user_id, conv_id)
            rid = (conv or {}).get("resume_id")
            if rid:
                base_resume = db.select_one("resumes", id=rid, user_id=user_id)
        for j in top_matches:
            try:
                cur_st = (j.get("application_status") or "").lower()
                if cur_st not in ("applied", "interview", "offer"):
                    db.update_by_id("jobs", j["id"], user_id, {"selected": True, "application_status": "shortlisted"})
                else:
                    db.update_by_id("jobs", j["id"], user_id, {"selected": True})
                comp_res = await research_company_and_contacts(user_id, j, conversation_id=conv_id or None)
                comp_row = comp_res.get("company")
                cust = await customize_resume_for_job(user_id, j, base_resume=base_resume)
                await generate_application_package(user_id, j, customized_resume=cust, company_row=comp_row)
                if conv_id:
                    db.append_conv_state_ids(user_id, conv_id, "shortlisted_job_ids", [j["id"]])
                    if comp_row:
                        db.append_conv_state_ids(user_id, conv_id, "company_ids", [comp_row["id"]])
                    c_ids = [c["id"] for c in (comp_res.get("contacts") or [])]
                    if c_ids:
                        db.append_conv_state_ids(user_id, conv_id, "contact_ids", c_ids)
                    if cust:
                        db.append_conv_state_ids(user_id, conv_id, "customized_resume_ids", [cust["id"]])
                prepared_ids.append(j["id"])
            except Exception as exc:
                errors.append(f"Auto-prep error for {j.get('title')}: {exc}")

    notif_res = await dispatch_job_notifications(user_id, new_jobs, conversation_id=conv_id)
    try:
        record_linkedin_sync_status(user_id, ok=(not errors), error="; ".join(errors) if errors else "")
    except Exception:
        pass

    # Persist run stats on monitor record
    rows = db.select_all("saved_searches", user_id=user_id)
    raw_row = next((r for r in rows if r.get("id") == monitor_id and r.get("query") == MONITOR_QUERY_TAG), None)
    sync_ts = utc_now()
    if raw_row:
        db.upsert(
            "saved_searches",
            {
                **raw_row,
                "source_status": {
                    "last_run_at": sync_ts,
                    "last_successful_sync": sync_ts if not errors else profile.get("last_successful_sync", ""),
                    "last_hr_radar_at": new_hr_ts,
                    "last_new_count": len(new_jobs),
                    "last_hr_count": hr_posts_count,
                    "last_prepared_count": len(prepared_ids),
                    "duplicate_count": dup_count,
                    "failed_searches": failed_searches,
                    "last_error": "; ".join(errors),
                    "last_sources": source_statuses,
                },
                "results_count": len(new_jobs),
            },
        )

    now_act = utc_now()
    db.upsert(
        "agent_activities",
        {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "agent_name": "Background Job Monitor",
            "command": f"Monitor '{profile['name']}'",
            "status": "completed" if not errors else "partial",
            "progress": 100,
            "summary": f"Found {len(new_jobs)} new job(s), auto-prepared {len(prepared_ids)}",
            "details": {
                "monitor_id": monitor_id,
                "conversation_id": conv_id,
                "new_jobs": len(new_jobs),
                "notifications": notif_res,
            },
            "started_at": now_act,
            "completed_at": now_act,
        },
    )

    return {
        "monitor_id": monitor_id,
        "conversation_id": conv_id,
        "new_jobs_count": len(new_jobs),
        "new_jobs": new_jobs,
        "hr_posts_count": hr_posts_count,
        "duplicate_count": dup_count,
        "failed_searches": failed_searches,
        "auto_prepared_ids": prepared_ids,
        "notifications_sent": notif_res,
        "source_statuses": source_statuses,
        "errors": errors,
    }


_SCHEDULER_RUNNING = False


async def run_due_monitors_once(max_per_tick: int = 5) -> int:
    global _SCHEDULER_RUNNING
    if _SCHEDULER_RUNNING:
        return 0
    _SCHEDULER_RUNNING = True
    try:
        rows = await asyncio.to_thread(db.select_all, "saved_searches")
        due_pairs: List[tuple] = []
        now = datetime.now(timezone.utc)

        for r in rows:
            if r.get("query") != MONITOR_QUERY_TAG:
                continue
            f = r.get("filters") or {}
            if not f.get("enabled", True):
                continue
            interval = max(5, int(f.get("interval_minutes") or 60))
            last_run = _parse_iso((r.get("source_status") or {}).get("last_run_at", ""))
            if not last_run or (now - last_run) >= timedelta(minutes=interval):
                due_pairs.append((r["user_id"], r["id"]))

        ran = 0
        for uid, mid in due_pairs[:max(1, int(max_per_tick or 1))]:
            try:
                await asyncio.wait_for(run_monitor_cycle(uid, mid), timeout=45.0)
                ran += 1
            except Exception as exc:
                logger.warning("Background monitor %s for user %s failed: %s", mid, uid, exc)
            await asyncio.sleep(0)
        return ran
    finally:
        _SCHEDULER_RUNNING = False


async def monitor_scheduler_loop(stop_event: asyncio.Event) -> None:
    logger.info("CareerPilot Background Job Monitor scheduler started.")
    # Give worker cold-start and initial health probes a clean window before background monitor ticks begin
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=180.0)
            break
        except asyncio.TimeoutError:
            pass
        try:
            await run_due_monitors_once(max_per_tick=1)
        except Exception as exc:
            logger.warning("Monitor scheduler tick error: %s", exc)
    logger.info("CareerPilot Background Job Monitor scheduler stopped.")
