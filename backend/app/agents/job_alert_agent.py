import hashlib
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple
from bs4 import BeautifulSoup

from ..database import db, utc_now
from ..services import gmail_service
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError
from .job_hunter import (
    _canonical_url,
    _extract_experience_from_text,
    _extract_skills_from_text,
    _infer_work_mode,
    _job_dedup_keys,
    _make_external_id,
)
from .job_matcher import score_jobs_for_user

JOB_ALERT_SENDERS = (
    "linkedin.com",
    "jobalerts-noreply@linkedin.com",
    "jobs-noreply@linkedin.com",
    "naukri.com",
    "indeed.com",
    "alert@indeed.com",
    "internshala.com",
    "wellfound.com",
    "angel.co",
    "foundit.in",
    "monsterindia.com",
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "smartrecruiters.com",
    "instahyre.com",
    "cutshort.io",
    "hirist.tech",
    "remotive.com",
    "arbeitnow.com",
    "glassdoor.com",
    "indeedemail.com",
)

ALERT_SUBJECT_KEYWORDS = (
    "job alert",
    "new job",
    "jobs for you",
    "recommended jobs",
    "matches your profile",
    "hiring for",
    "opening for",
    "internship alert",
    "careers alert",
    "opportunities matching",
    "new roles",
)

NON_JOB_LINK_WORDS = (
    "unsubscribe",
    "opt-out",
    "optout",
    "privacy",
    "terms",
    "manage-alerts",
    "notification-settings",
    "help.linkedin",
    "support.",
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "youtube.com",
    "play.google.com",
    "apps.apple.com",
    "mailto:",
)

JOB_URL_HINTS = (
    "/jobs/view",
    "/job/",
    "/jobs/",
    "jobid=",
    "jk=",
    "job-listings",
    "internship/detail",
    "apply",
    "boards.greenhouse.io",
    "jobs.lever.co",
    "naukri.com/job-listings",
    "indeed.com/rc/clk",
    "indeed.com/viewjob",
    "internshala.com/internship",
    "wellfound.com/jobs",
    "foundit.in/job",
)


def is_job_alert_email(sender: str, subject: str, body_text: str = "") -> Tuple[bool, str]:
    s_low = (sender or "").lower()
    sub_low = (subject or "").lower()
    body_low = (body_text or "")[:1200].lower()

    matched_sender = next((dom for dom in JOB_ALERT_SENDERS if dom in s_low), "")
    has_alert_subject = any(kw in sub_low for kw in ALERT_SUBJECT_KEYWORDS)
    has_job_links_in_body = any(hint in body_low for hint in ("apply", "job alert", "view job", "recommended job"))

    if matched_sender and (has_alert_subject or has_job_links_in_body or "job" in sub_low or "intern" in sub_low or "developer" in sub_low or "engineer" in sub_low):
        return True, _detect_alert_source(sender, "")
    if has_alert_subject and has_job_links_in_body:
        return True, _detect_alert_source(sender, "")
    return False, ""


def _detect_alert_source(sender: str, url: str) -> str:
    combo = f"{sender} {url}".lower()
    if "linkedin" in combo:
        return "LinkedIn Job Alert"
    if "naukri" in combo:
        return "Naukri Job Alert"
    if "indeed" in combo:
        return "Indeed Job Alert"
    if "internshala" in combo:
        return "Internshala Job Alert"
    if "wellfound" in combo or "angel.co" in combo:
        return "Wellfound Job Alert"
    if "foundit" in combo or "monster" in combo:
        return "Foundit Job Alert"
    if "greenhouse" in combo:
        return "Greenhouse Alert"
    if "lever.co" in combo:
        return "Lever Alert"
    return "Job Alert Email"


def _clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def _extract_salary_from_text(text: str) -> str:
    m = re.search(
        r"((?:₹|Rs\.?|INR|\$|USD)\s*[\d,.]+\s*(?:LPA|lac|lakhs|k|K|M|/yr|/year|/month|per\s+month)?(?:\s*[-–to]+\s*(?:₹|Rs\.?|INR|\$|USD)?\s*[\d,.]+\s*(?:LPA|lac|lakhs|k|K|M|/yr|/year|/month)?)?|\d+\s*[-–to]+\s*\d+\s*LPA)",
        text or "",
        re.I,
    )
    return _clean_text(m.group(0)) if m else ""


def _parse_jobs_from_html_or_text(sender: str, subject: str, text_body: str, html_body: str) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    seen_urls = set()

    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not href.startswith("http"):
                continue
            low_href = href.lower()
            if any(bad in low_href for bad in NON_JOB_LINK_WORDS):
                continue
            link_text = _clean_text(a.get_text(" ", strip=True))
            if not link_text or len(link_text) < 3 or link_text.lower() in ("view all jobs", "see all", "unsubscribe", "help"):
                continue
            if not (any(h in low_href for h in JOB_URL_HINTS) or len(link_text.split()) >= 2):
                continue

            parent_block = a.find_parent(["tr", "div", "li", "td", "section", "p"]) or a.parent
            ctx_text = _clean_text(parent_block.get_text(" | ", strip=True)) if parent_block else link_text
            if "unsubscribe" in ctx_text.lower() and len(ctx_text) > 350:
                ctx_text = link_text

            canon = _canonical_url(href)
            if not canon or canon in seen_urls:
                continue
            seen_urls.add(canon)

            title = link_text
            if link_text.lower() in ("view job", "apply now", "apply", "see job"):
                parts = [p.strip() for p in re.split(r"[|\n·—-]", ctx_text) if p.strip() and "apply" not in p.lower()]
                if parts:
                    title = parts[0][:120]

            # Heuristic parse "Title - Company - Location" or "Title at Company"
            company = ""
            location = ""
            m_at = re.search(r"^(.+?)\s+(?:at|@)\s+([^|\-·,]+)(?:[|\-·,]\s*(.+))?$", ctx_text, re.I)
            if m_at:
                if len(title) < 5 or title.lower() in ("view job", "apply"):
                    title = _clean_text(m_at.group(1))
                company = _clean_text(m_at.group(2))
                location = _clean_text(m_at.group(3) or "")
            else:
                segs = [p.strip() for p in re.split(r"\s*\|\s*|\s+·\s+|\s+—\s+", ctx_text) if p.strip()]
                if len(segs) >= 2:
                    if segs[0].lower() == title.lower():
                        company = segs[1][:80]
                        if len(segs) >= 3:
                            location = segs[2][:80]
                    else:
                        company = segs[0][:80]
                        if len(segs) >= 3:
                            location = segs[2][:80]

            if not company:
                company = "Unknown Company"

            candidates.append(
                {
                    "title": title[:140],
                    "company": company[:100],
                    "location": location[:100] or ("Remote" if "remote" in ctx_text.lower() else ""),
                    "salary": _extract_salary_from_text(ctx_text),
                    "experience_required": _extract_experience_from_text(ctx_text),
                    "description": ctx_text[:1500],
                    "required_skills": _extract_skills_from_text(f"{title} {ctx_text}"),
                    "application_url": href,
                    "source": _detect_alert_source(sender, href),
                }
            )

    if not candidates and text_body:
        url_pattern = re.compile(r"https?://[^\s<>\"')]+")
        lines = [ln.strip() for ln in text_body.splitlines() if ln.strip()]
        for idx, line in enumerate(lines):
            urls = url_pattern.findall(line)
            for u in urls:
                if any(bad in u.lower() for bad in NON_JOB_LINK_WORDS):
                    continue
                canon = _canonical_url(u)
                if not canon or canon in seen_urls:
                    continue
                seen_urls.add(canon)
                window_lines = lines[max(0, idx - 3) : min(len(lines), idx + 3)]
                ctx = " | ".join(w for w in window_lines if not w.startswith("http"))
                title = ""
                company = ""
                location = ""
                for w in reversed(lines[max(0, idx - 3) : idx + 1]):
                    cleaned = url_pattern.sub("", w).strip(" -|•")
                    if not cleaned:
                        continue
                    m_role_comp = re.match(r"^(.+?)\s+(?:at|@|-)\s+([^(\n|]+)(?:\(([^)]+)\))?$", cleaned, re.I)
                    if m_role_comp:
                        title = _clean_text(m_role_comp.group(1))
                        company = _clean_text(m_role_comp.group(2))
                        location = _clean_text(m_role_comp.group(3) or "")
                        break
                    elif not title:
                        title = cleaned[:120]
                if not title:
                    title = _clean_text(subject)[:100] or "Job Opportunity"
                candidates.append(
                    {
                        "title": title[:140],
                        "company": (company or "Hiring Company")[:100],
                        "location": location[:100] or ("Remote" if "remote" in ctx.lower() else ""),
                        "salary": _extract_salary_from_text(ctx),
                        "experience_required": _extract_experience_from_text(ctx),
                        "description": ctx[:1500] or subject,
                        "required_skills": _extract_skills_from_text(f"{title} {ctx}"),
                        "application_url": u.rstrip(".,;"),
                        "source": _detect_alert_source(sender, u),
                    }
                )

    return candidates[:25]


async def _refine_jobs_with_llm(
    user_id: str,
    sender: str,
    subject: str,
    raw_text: str,
    heuristic_jobs: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not raw_text.strip() or not heuristic_jobs:
        return heuristic_jobs
    try:
        prompt = f"""Extract structured job listings from this real job alert email.
ONLY extract jobs genuinely present in the email with their actual application URLs from the email. Never invent jobs, URLs, salaries, or companies.

Sender: {sender}
Subject: {subject}
Candidate URLs found in email: {[j.get('application_url') for j in heuristic_jobs[:15]]}
Email Text:
{raw_text[:4500]}

Return JSON object with key "jobs": array of {{
  "title": string,
  "company": string,
  "location": string,
  "salary": string,
  "experience_required": string,
  "description": string,
  "application_url": string
}}."""
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="You parse job alert emails accurately. Never fabricate any field or URL.",
            temperature=0.1,
        )
        llm_jobs = (res.get("data") or {}).get("jobs") or []
        valid_urls = {_canonical_url(j.get("application_url", "")): j.get("application_url", "") for j in heuristic_jobs if j.get("application_url")}
        cleaned: List[Dict[str, Any]] = []
        for item in llm_jobs:
            url = (item.get("application_url") or "").strip()
            canon = _canonical_url(url)
            if not url or not canon or (valid_urls and canon not in valid_urls):
                continue
            title = _clean_text(item.get("title") or "")
            company = _clean_text(item.get("company") or "")
            if not title or not company:
                continue
            desc = _clean_text(item.get("description") or f"{title} at {company}")
            cleaned.append(
                {
                    "title": title[:140],
                    "company": company[:100],
                    "location": _clean_text(item.get("location") or ""),
                    "salary": _clean_text(item.get("salary") or ""),
                    "experience_required": _clean_text(item.get("experience_required") or ""),
                    "description": desc[:1500],
                    "required_skills": _extract_skills_from_text(f"{title} {desc}"),
                    "application_url": valid_urls.get(canon, url),
                    "source": _detect_alert_source(sender, url),
                }
            )
        return cleaned if cleaned else heuristic_jobs
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        return heuristic_jobs


def _get_synced_email_ids(user_id: str) -> set:
    rows = db.select_all("saved_searches", user_id=user_id)
    for r in rows:
        if r.get("query") == "__ALERT_SYNC__":
            return set((r.get("filters") or {}).get("message_ids") or [])
    return set()


def _save_synced_email_ids(user_id: str, msg_ids: set) -> None:
    rows = db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == "__ALERT_SYNC__"), None)
    recent_ids = list(msg_ids)[-400:]
    payload = {
        "id": row["id"] if row else str(uuid.uuid4()),
        "user_id": user_id,
        "query": "__ALERT_SYNC__",
        "filters": {"message_ids": recent_ids},
        "source_status": {"last_sync_at": utc_now()},
        "results_count": len(recent_ids),
        "created_at": utc_now(),
    }
    db.upsert("saved_searches", payload)


async def ingest_raw_alert_email(
    user_id: str,
    sender: str,
    subject: str,
    text_body: str = "",
    html_body: str = "",
    received_at: str = "",
    email_message_id: str = "",
    conversation_id: Optional[str] = None,
    preferences_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    plain = text_body or (BeautifulSoup(html_body, "html.parser").get_text("\n", strip=True) if html_body else "")
    is_alert, source_name = is_job_alert_email(sender, subject, plain)
    if not is_alert:
        return {
            "accepted": False,
            "reason": "Ignored non-job personal or unrelated email.",
            "new_jobs": [],
            "duplicate_count": 0,
        }

    heuristic = _parse_jobs_from_html_or_text(sender, subject, text_body, html_body)
    extracted = await _refine_jobs_with_llm(user_id, sender, subject, plain, heuristic)

    existing_jobs = db.select_all("jobs", user_id=user_id)
    seen_urls = {_canonical_url(j.get("application_url", "")) for j in existing_jobs if j.get("application_url")}
    seen_sigs = set()
    for ej in existing_jobs:
        _, sig = _job_dedup_keys(ej.get("title", ""), ej.get("company", ""), ej.get("location", ""), ej.get("application_url", ""))
        seen_sigs.add(sig)

    now = utc_now()
    search_session_id = str(uuid.uuid4())
    new_job_ids: List[str] = []
    new_jobs: List[Dict[str, Any]] = []
    duplicates = 0

    for item in extracted:
        url = (item.get("application_url") or "").strip()
        if not url:
            continue
        canon, sig = _job_dedup_keys(item["title"], item["company"], item.get("location", ""), url)
        if (canon and canon in seen_urls) or sig in seen_sigs:
            duplicates += 1
            continue
        if canon:
            seen_urls.add(canon)
        seen_sigs.add(sig)

        jid = str(uuid.uuid4())
        record = {
            "id": jid,
            "user_id": user_id,
            "external_id": _make_external_id(item["title"], item["company"], url),
            "title": item["title"],
            "company": item["company"],
            "location": item.get("location") or "",
            "work_mode": _infer_work_mode(item.get("description", ""), item.get("location", "")),
            "employment_type": "Internship" if "intern" in item["title"].lower() else "Full-time",
            "salary": item.get("salary") or "",
            "experience_required": item.get("experience_required") or "",
            "required_skills": item.get("required_skills") or [],
            "description": item.get("description") or subject,
            "posted_date": received_at[:16] if received_at else now[:10],
            "source": item.get("source") or source_name or "Job Alert Email",
            "application_url": _canonical_url(url) or url,
            "is_duplicate": False,
            "is_expired": False,
            "match_score": 0,
            "match_category": "Unscored",
            "match_breakdown": {},
            "why_suitable": f"Ingested from {source_name or 'Job Alert Email'}",
            "matching_skills": [],
            "missing_skills": [],
            "potential_concerns": [],
            "selected": False,
            "application_status": "Discovered",
            "status_history": [
                {
                    "status": "Discovered",
                    "changed_at": now,
                    "first_discovered_at": now,
                    "search_session_id": search_session_id,
                    "conversation_id": conversation_id or "",
                    "note": f"Alert subject: {subject[:100]}",
                }
            ],
            "notes": f"Alert subject: {subject[:120]}" + (f" [msg:{email_message_id}]" if email_message_id else ""),
            "discovered_at": now,
            "updated_at": now,
        }
        saved = db.upsert("jobs", record, conflict_cols=["user_id", "external_id"])
        new_job_ids.append(saved["id"])
        new_jobs.append(saved)

    if new_job_ids:
        scored = await score_jobs_for_user(user_id, new_job_ids, preferences_override=preferences_override)
        new_jobs = scored or new_jobs
        if conversation_id:
            db.append_conv_state_ids(user_id, conversation_id, "job_ids", new_job_ids)
        db.upsert(
            "agent_activities",
            {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "agent_name": "Job Alert Email Agent",
                "command": f"Ingested {len(new_jobs)} new job(s) from {source_name or 'Job Alert Email'}",
                "status": "completed",
                "progress": 100,
                "summary": f"Ingested {len(new_jobs)} job(s), skipped {duplicates} duplicate(s).",
                "details": {"subject": subject, "duplicates_skipped": duplicates, "conversation_id": conversation_id},
                "started_at": now,
                "completed_at": now,
            },
        )

    return {
        "accepted": True,
        "source": source_name,
        "new_jobs": new_jobs,
        "discovered_count": len(new_jobs),
        "duplicate_count": duplicates,
    }


async def ingest_gmail_job_alerts(
    user_id: str,
    label_id: Optional[str] = None,
    max_emails: int = 12,
    conversation_id: Optional[str] = None,
    preferences_override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    gmail_query = (
        "(from:(linkedin.com OR naukri.com OR indeed.com OR internshala.com OR wellfound.com OR foundit.in OR greenhouse.io OR lever.co) "
        "OR subject:(\"job alert\" OR \"new jobs\" OR \"jobs for you\" OR \"recommended jobs\")) newer_than:7d"
    )
    messages = await gmail_service.fetch_gmail_messages(
        user_id=user_id,
        query=gmail_query,
        label_id=label_id,
        max_results=max_emails,
    )
    synced_ids = _get_synced_email_ids(user_id)
    all_new_jobs: List[Dict[str, Any]] = []
    ingested_emails = 0
    ignored_emails = 0
    already_synced = 0
    total_dupes = 0

    for msg in messages:
        mid = msg.get("id") or hashlib.sha256(f"{msg.get('subject')}{msg.get('date')}".encode()).hexdigest()[:16]
        if mid in synced_ids:
            already_synced += 1
            continue
        res = await ingest_raw_alert_email(
            user_id=user_id,
            sender=msg.get("sender", ""),
            subject=msg.get("subject", ""),
            text_body=msg.get("text_body", ""),
            html_body=msg.get("html_body", ""),
            received_at=msg.get("date", ""),
            email_message_id=mid,
            conversation_id=conversation_id,
            preferences_override=preferences_override,
        )
        synced_ids.add(mid)
        if res.get("accepted"):
            ingested_emails += 1
            all_new_jobs.extend(res.get("new_jobs") or [])
            total_dupes += res.get("duplicate_count", 0)
        else:
            ignored_emails += 1

    _save_synced_email_ids(user_id, synced_ids)
    return {
        "emails_scanned": len(messages),
        "ingested_emails": ingested_emails,
        "ignored_personal_emails": ignored_emails,
        "already_synced_count": already_synced,
        "discovered_count": len(all_new_jobs),
        "duplicate_count": total_dupes,
        "new_jobs": all_new_jobs,
    }
