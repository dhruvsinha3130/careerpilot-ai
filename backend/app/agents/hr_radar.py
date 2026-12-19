import asyncio
import re
import uuid
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
import httpx
from bs4 import BeautifulSoup

from ..database import db, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError
from ..services.resume_parser import COMMON_SKILLS
from ..services.linkedin_service import get_saved_search_urls, record_linkedin_sync_status
from .company_researcher import _crawl_company_public_contacts
from .job_hunter import HEADERS, _canonical_url, analyze_experience_eligibility, classify_freshness

HR_RADAR_QUERY_TAG = "__HR_RADAR__"

POST_CATEGORIES = (
    "CONFIRMED_OPENING",
    "ACTIVE_HIRING",
    "FRESHER_HIRING",
    "RECRUITER_NETWORKING",
    "TALENT_POOL",
    "REFERRAL_OPPORTUNITY",
    "FUTURE_COLLABORATION",
    "GENERAL_NETWORKING",
    "IRRELEVANT",
)

INTENT_KEYWORDS = {
    "CONFIRMED_OPENING": ("we are hiring for", "vacancy for", "open position", "apply here", "apply now", "job id", "careers/"),
    "FRESHER_HIRING": ("freshers", "fresher", "graduate hiring", "0-1 year", "0–1 year", "entry-level", "entry level", "trainee", "internship", "intern ", "campus hiring", "off-campus"),
    "REFERRAL_OPPORTUNITY": ("happy to refer", "can refer", "referral", "dm me for referral", "refer candidates"),
    "FUTURE_COLLABORATION": ("future projects", "future collaborations", "future opportunities", "potential collaborations", "pipeline"),
    "TALENT_POOL": ("building a talent", "talent network", "talent pool", "collecting resumes", "share your resume", "dm your resume", "drop your cv", "send cv", "upcoming opportunities", "upcoming hiring"),
    "RECRUITER_NETWORKING": ("looking to connect", "let's connect", "connect with", "open to connect", "networking with"),
    "ACTIVE_HIRING": ("actively hiring", "hiring immediately", "immediate joiners", "looking for developers", "looking for python", "looking for mern", "looking for candidates", "we are hiring", "hiring for multiple"),
}


def _extract_skills(text: str) -> List[str]:
    low = (text or "").lower()
    found = []
    for s in COMMON_SKILLS:
        pat = r"(?<![a-z0-9])" + re.escape(s.lower()) + r"(?![a-z0-9])"
        if re.search(pat, low):
            found.append(s)
    # Also check common BI / analyst / MERN terms
    for extra in ("Power BI", "Excel", "Business Intelligence", "Reporting", "Tableau", "MERN", "Next.js", "Tailwind"):
        if extra.lower() in low and extra not in found:
            found.append(extra)
    return found[:15]


def _classify_post_category(text: str) -> Tuple[str, str]:
    low = (text or "").lower()
    if any(k in low for k in INTENT_KEYWORDS["FRESHER_HIRING"]) and any(k in low for k in ("hiring", "looking", "apply", "resume", "open", "join")):
        return "FRESHER_HIRING", "Explicit fresher / entry-level / graduate / intern hiring signal."
    if any(k in low for k in INTENT_KEYWORDS["CONFIRMED_OPENING"]) and ("http" in low or "apply" in low):
        return "CONFIRMED_OPENING", "Explicit open vacancy with application details."
    if any(k in low for k in INTENT_KEYWORDS["REFERRAL_OPPORTUNITY"]):
        return "REFERRAL_OPPORTUNITY", "Employee or hiring lead offering referral support."
    if any(k in low for k in INTENT_KEYWORDS["FUTURE_COLLABORATION"]) and any(k in low for k in INTENT_KEYWORDS["RECRUITER_NETWORKING"]):
        return "FUTURE_COLLABORATION", "Networking for upcoming projects and future collaborations (not a confirmed immediate vacancy)."
    if any(k in low for k in INTENT_KEYWORDS["TALENT_POOL"]):
        return "TALENT_POOL", "Recruiter collecting profiles / building talent pipeline."
    if any(k in low for k in INTENT_KEYWORDS["RECRUITER_NETWORKING"]):
        return "RECRUITER_NETWORKING", "Recruiter inviting skilled professionals to connect."
    if any(k in low for k in INTENT_KEYWORDS["ACTIVE_HIRING"]):
        return "ACTIVE_HIRING", "Recruiter or hiring manager actively sourcing candidates."
    if any(k in low for k in ("developer", "engineer", "analyst", "talent", "career", "hiring", "intern")):
        return "GENERAL_NETWORKING", "General professional networking signal (no confirmed open requisition)."
    return "IRRELEVANT", "No clear hiring, referral, or talent networking intent detected."


def _extract_post_fields(raw_text: str, author_name: str = "", designation: str = "", company: str = "", post_url: str = "") -> Dict[str, Any]:
    text = (raw_text or "").strip()
    skills = _extract_skills(text)
    urls = re.findall(r"https?://[^\s<>\"')]+", text)
    emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    public_emails = [e for e in emails if not any(bad in e.lower() for bad in ("example.com", "noreply"))]

    app_url = ""
    for u in urls:
        if "linkedin.com/posts" not in u.lower() and not any(s in u.lower() for s in ("bit.ly", "utm_")) or "careers" in u.lower() or "apply" in u.lower() or "greenhouse" in u.lower() or "lever.co" in u.lower():
            app_url = u.rstrip(".,)")
            break

    role_m = re.search(
        r"(?:looking for|hiring|connect with|seeking|for)\s+(?:skilled\s+)?([A-Z][A-Za-z0-9/&,\s-]{3,80}?)(?:!|\.|\n|especially|experienced|with|$)",
        text,
    )
    job_title = role_m.group(1).strip(" .,-") if role_m else ""
    exp_m = re.search(r"(\d+\s*[-–to]+\s*\d+\s*years?|\d+\+?\s*years?|fresher[s]?|entry[\s-]level|graduate|0[\s-]1\s*years?)", text, re.I)
    exp_req = exp_m.group(0).strip() if exp_m else ("Freshers / Entry-level mentioned" if "fresher" in text.lower() else "Not specified")
    loc_m = re.search(r"\b(India|Remote|Bangalore|Bengaluru|Hyderabad|Pune|Mumbai|Delhi|Noida|Gurgaon|USA|UK|Europe|Global)\b", text, re.I)
    location = loc_m.group(0) if loc_m else ("Country/location requested" if "country" in text.lower() else "")

    return {
        "author_name": author_name.strip() or "Public Poster (See Source URL)",
        "designation": designation.strip() or ("Recruiter / Hiring Contact" if "recruit" in text.lower() or "hr" in text.lower() else "Professional Poster"),
        "company": company.strip() or "See Author Profile",
        "job_title": job_title[:100],
        "required_skills": skills,
        "experience_requirements": exp_req,
        "location": location,
        "public_email": public_emails[0] if public_emails else "",
        "email_status": "Publicly available but unverified" if public_emails else "Unavailable",
        "application_url": app_url,
        "contact_options": {
            "linkedin_connect": bool(post_url or author_name),
            "comment_invited": any(k in text.lower() for k in ("drop your", "comment below", "below")),
            "dm_invited": any(k in text.lower() for k in ("dm", "message me", "reach out")),
            "email_listed": bool(public_emails),
        },
    }


def _classify_poster_role(designation: str, author_name: str, company: str) -> Tuple[str, str]:
    d = f"{designation} {author_name}".lower()
    if any(k in d for k in ("recruit", "talent acquisition", "hr", "human resources", "people ops", "staffing")):
        return "Recruiter", f"Prioritize {author_name or 'the original poster'} first — they directly handle recruiting/talent screening at {company or 'this company'}."
    if any(k in d for k in ("hiring manager", "engineering manager", "tech lead", "team lead", "vp engineering", "cto", "maintainer")):
        return "Hiring Manager", f"Prioritize {author_name or 'the hiring manager'} first — they evaluate technical fit directly for the team."
    if any(k in d for k in ("founder", "co-founder", "ceo", "owner")):
        return "Founder", (
            f"Original poster ({author_name or 'Founder'}) is a Founder/Owner. "
            f"Message them directly if it's an early-stage team, or pair with a Technical Recruiter/Hiring Manager for formal screening."
        )
    return "General Contact", f"Original poster ({author_name or 'Author'}) shared this signal; check whether a dedicated Recruiter or Hiring Manager at {company or 'the company'} also owns the role."


def _select_first_contact_strategy(
    category: str,
    extracted: Dict[str, Any],
    relevance_score: int,
    matching_skills: List[str],
    missing_skills: List[str],
    elig_check: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    opts = extracted.get("contact_options") or {}
    has_app_link = bool(extracted.get("application_url"))
    email_status = extracted.get("email_status") or ("Publicly available but unverified" if extracted.get("public_email") else "Unavailable")
    has_usable_email = bool(extracted.get("public_email")) and email_status != "Unavailable"
    poster_role, contact_priority_note = _classify_poster_role(
        extracted.get("designation") or "",
        extracted.get("author_name") or "",
        extracted.get("company") or "",
    )

    if elig_check and elig_check.get("min_years_required", 0) >= 4.0 and not elig_check.get("freshers_eligible"):
        return {
            "recommended_strategy": "Skip",
            "recommended_actions": ["Skip: requires senior experience outside fresher/junior eligibility"],
            "attach_resume": False,
            "why": f"Mandatory experience requirement ({elig_check.get('min_years_required')}y+) exceeds fresher/entry-level eligibility.",
            "follow_up_strategy": "No outreach recommended.",
            "poster_role_type": poster_role,
            "contact_priority_note": contact_priority_note,
        }

    if category == "IRRELEVANT" or relevance_score < 28:
        return {
            "recommended_strategy": "Skip",
            "recommended_actions": ["Skip outreach due to low relevance or missing role fit"],
            "attach_resume": False,
            "why": f"Post relevance to your verified resume is {relevance_score}% ({', '.join(missing_skills[:4]) or 'no clear hiring/skill match'}).",
            "follow_up_strategy": "No outreach recommended.",
            "poster_role_type": poster_role,
            "contact_priority_note": contact_priority_note,
        }

    # Priority 6 exact 8 decision choices:
    # Apply First | LinkedIn Connection Request First | LinkedIn DM First | Email First | Apply + HR Outreach | Referral Request | Networking First | Skip
    if category == "CONFIRMED_OPENING" and has_app_link:
        if opts.get("dm_invited") or has_usable_email or poster_role in ("Recruiter", "Hiring Manager"):
            strategy = "Apply + HR Outreach"
            actions = ["Apply through official job link first", "Send LinkedIn connection request", "Send LinkedIn DM"]
            why = "Confirmed opening with official application link + identifiable HR/hiring contact. Apply first, then message the contact."
        else:
            strategy = "Apply First"
            actions = ["Apply through official job link first", "Track application status"]
            why = "Confirmed vacancy with an official application URL. Submit via the official link first."
        attach = True
    elif category == "REFERRAL_OPPORTUNITY":
        strategy = "Referral Request"
        actions = ["Send LinkedIn connection request", "Send referral request message", "Share tailored resume"]
        attach = True
        why = "The author indicated referral availability. Send a concise referral request citing 1–2 matching projects."
    elif category in ("RECRUITER_NETWORKING", "FUTURE_COLLABORATION", "TALENT_POOL", "GENERAL_NETWORKING"):
        if has_usable_email and (category == "TALENT_POOL" or opts.get("email_listed")):
            strategy = "Email First"
            actions = ["Send cold email with resume", "Follow up on LinkedIn"]
            attach = True
        elif opts.get("dm_invited"):
            strategy = "LinkedIn DM First"
            actions = ["Send LinkedIn DM", "Send LinkedIn connection request"]
            attach = True
        elif category in ("RECRUITER_NETWORKING", "FUTURE_COLLABORATION", "TALENT_POOL"):
            strategy = "LinkedIn Connection Request First"
            actions = ["Send LinkedIn connection request", "Send LinkedIn DM after acceptance"]
            attach = category == "TALENT_POOL"
        else:
            strategy = "Networking First"
            actions = ["Send LinkedIn connection request", "Build relationship without hard-pitching a vacancy"]
            attach = False
        if opts.get("comment_invited"):
            actions.append("Comment on post")
        why = (
            f"Classified as '{category}' (not an immediate confirmed vacancy). "
            f"Highlight your verified skills ({', '.join(matching_skills[:4]) or 'core stack'}). "
            f"{'Email omitted as first choice because no public professional email is verified.' if not has_usable_email else ''}"
        ).strip()
    else:
        # ACTIVE_HIRING / FRESHER_HIRING without explicit external portal URL
        if has_usable_email:
            strategy = "Email First"
            actions = ["Send cold email with tailored resume", "Send LinkedIn connection request"]
        elif opts.get("dm_invited"):
            strategy = "LinkedIn DM First"
            actions = ["Send LinkedIn connection request", "Send LinkedIn DM"]
        else:
            strategy = "LinkedIn Connection Request First"
            actions = ["Send LinkedIn connection request", "Send LinkedIn DM"]
        attach = True
        why = f"Classified as {category}: act early while the team is actively sourcing fresher/junior candidates."

    return {
        "recommended_strategy": strategy,
        "recommended_actions": actions[:4],
        "attach_resume": attach,
        "why": why,
        "follow_up_strategy": "Wait 3–5 business days after connecting/applying; send 1 concise follow-up referencing your shared skills, and close gracefully at Day 7–10 if silent.",
        "poster_role_type": poster_role,
        "contact_priority_note": contact_priority_note,
    }


def _build_post_messages(
    profile: Dict[str, Any],
    extracted: Dict[str, Any],
    category: str,
    matching_skills: List[str],
    missing_skills: List[str],
    raw_text: str,
    strategy_info: Dict[str, Any],
) -> Dict[str, str]:
    cand_name = profile.get("full_name") or "Candidate"
    first_author = (extracted.get("author_name") or "there").split()[0]
    if first_author.lower() in ("public", "see"):
        first_author = "there"
    company = extracted.get("company") or "your team"
    skills_txt = ", ".join(matching_skills[:4]) or ", ".join((profile.get("skills") or [])[:4]) or "software development"
    projects = [p.get("name") for p in (profile.get("projects") or []) if isinstance(p, dict) and p.get("name")]
    proj_ref = f" including {projects[0]}" if projects else ""
    role_ref = extracted.get("job_title") or "upcoming engineering opportunities"

    if category in ("RECRUITER_NETWORKING", "FUTURE_COLLABORATION", "TALENT_POOL", "GENERAL_NETWORKING"):
        conn_note = (
            f"Hi {first_author}, saw your post on connecting with professionals skilled in {skills_txt}. "
            f"I have hands-on project work in {skills_txt}{proj_ref} and would love to connect for future opportunities!"
        )[:295]
        dm_draft = (
            f"Hi {first_author}, thanks for connecting! I noticed your post about {category.lower()} around {role_ref}.\n\n"
            f"My verified background covers {skills_txt}{proj_ref}, based in {profile.get('location') or 'India'}. "
            f"{'I would be glad to share my resume for your talent pipeline whenever future roles open up.' if strategy_info.get('attach_resume') else 'Would appreciate staying in touch as relevant opportunities open.'}\n\nBest,\n{cand_name}"
        )
        cold_email = (
            f"Subject: Connecting re: your post on {role_ref} ({skills_txt})\n\n"
            f"Hi {first_author},\n\nI saw your recent post inviting professionals in {skills_txt} to connect for upcoming projects at {company}. "
            f"I bring hands-on project experience in {skills_txt}{proj_ref} and wanted to introduce myself for your talent network.\n\n"
            f"Thank you for your time!\n{cand_name}"
        )
        comment = (
            f"Great initiative connecting professionals in this space! I work with {skills_txt}{proj_ref} "
            f"({profile.get('location') or 'India'}) and would love to connect and explore future opportunities."
        )
    else:
        conn_note = (
            f"Hi {first_author}, saw your post hiring for {role_ref} at {company}. "
            f"With hands-on experience in {skills_txt}{proj_ref}, I'd love to connect and learn more!"
        )[:295]
        dm_draft = (
            f"Hi {first_author}, thanks for connecting! Reaching out regarding your hiring post for {role_ref} at {company}.\n\n"
            f"My resume aligns on {skills_txt}{proj_ref}. I would welcome a quick conversation or the chance to share my tailored resume.\n\nBest,\n{cand_name}"
        )
        cold_email = (
            f"Subject: Application Inquiry — {role_ref} at {company} ({cand_name})\n\n"
            f"Hi {first_author},\n\nI read your post about hiring for {role_ref} at {company}. My verified skills in {skills_txt}{proj_ref} "
            f"match what your team is seeking. I would appreciate the opportunity to share my tailored resume for consideration.\n\nBest regards,\n{cand_name}"
        )
        comment = (
            f"Interested! My verified experience includes {skills_txt}{proj_ref} ({profile.get('location') or 'India'}). Sent a connection request!"
        )

    referral_request = (
        f"Hi {first_author},\n\nI hope you're doing well! Following up on {role_ref} at {company}, my hands-on work in {skills_txt}{proj_ref} "
        f"closely matches the core stack. If you feel my profile fits, would you be open to referring me or pointing me to the hiring team?\n\n"
        f"Happy to send over my tailored resume right away. Thank you!\n{cand_name}"
    )
    follow_up_message = (
        f"Hi {first_author}, just checking in politely on my earlier note regarding {role_ref} at {company}. "
        f"I remain very interested and continue building with {skills_txt}{proj_ref}. Happy to share any additional details whenever convenient.\n\nBest,\n{cand_name}"
    )

    if missing_skills:
        dm_draft += f"\n\n(Note for your review: post also mentioned {', '.join(missing_skills[:3])}, which was honestly omitted because it is not in your resume.)"

    final_email = cold_email if extracted.get("public_email") else f"[Email address Unavailable publicly — prepare for LinkedIn DM/Connect instead]\n\n{cold_email}"
    return {
        "connection_note": conn_note,
        "dm_draft": dm_draft,
        "email_draft": final_email,
        "cold_email": final_email,
        "referral_request": referral_request,
        "follow_up_message": follow_up_message,
        "comment_suggestion": comment,
    }


def _to_hr_radar_view(row: Dict[str, Any]) -> Dict[str, Any]:
    f = dict(row.get("filters") or {})
    f["id"] = row["id"]
    f["created_at"] = row.get("created_at") or ""
    return f


def list_hr_radar_posts(
    user_id: str,
    conversation_id: Optional[str] = None,
    saved_rows: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    rows = saved_rows if saved_rows is not None else db.select_all("saved_searches", user_id=user_id, order_by="created_at")
    posts = [_to_hr_radar_view(r) for r in rows if r.get("query") == HR_RADAR_QUERY_TAG]
    if conversation_id:
        posts = [p for p in posts if p.get("conversation_id") == conversation_id]
    posts.sort(key=lambda x: (x.get("relevance_score", 0), x.get("discovered_at", "")), reverse=True)
    return posts


async def analyze_hr_post(
    user_id: str,
    raw_text: str,
    post_url: str = "",
    author_name: str = "",
    designation: str = "",
    company: str = "",
    post_date: str = "",
    source_name: str = "LinkedIn Post",
    conversation_id: Optional[str] = None,
    use_llm: bool = True,
    allow_company_crawl: bool = True,
    prefetched_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ctx = prefetched_ctx or {}
    profile = ctx.get("profile")
    if profile is None:
        profile = db.select_one("profiles", id=user_id) or {}
        if conversation_id:
            conv = db.get_conversation(user_id, conversation_id)
            rid = (conv or {}).get("resume_id")
            if rid:
                r_doc = db.select_one("resumes", id=rid, user_id=user_id)
                sd = (r_doc or {}).get("structured_data") or {}
                if sd.get("skills"):
                    profile = {**profile, "skills": sd.get("skills"), "projects": sd.get("projects") or profile.get("projects", [])}

    extracted = _extract_post_fields(raw_text, author_name, designation, company, post_url)
    category, hiring_intent = _classify_post_category(raw_text)

    # Optional Gemini refinement without hallucinating unseen facts (enabled for manual post analysis; skipped in fast batch discovery)
    if use_llm:
        try:
            prompt = f"""Analyze this real HR / Recruiter / Hiring post accurately. Never invent emails, company names, or facts absent from the text.

Post Text:
{raw_text[:2800]}

Post URL: {post_url}
Classify category strictly as one of: {list(POST_CATEGORIES)}
Note: If it invites people to connect for future projects without a specific open vacancy, classify as "Future Collaboration" or "Recruiter Networking", NOT "Confirmed Job Opening".

Return JSON: {{
  "author_name": string,
  "designation": string,
  "company": string,
  "category": string,
  "hiring_intent": string,
  "job_title": string,
  "required_skills": [string],
  "experience_requirements": string,
  "location": string
}}"""
            res = await asyncio.wait_for(
                llm_service.generate_json(
                    user_id=user_id,
                    prompt=prompt,
                    system_instruction="You classify hiring and networking posts honestly without inventing details.",
                    temperature=0.1,
                ),
                timeout=12.0,
            )
            d = res.get("data") or {}
            if d.get("category") in POST_CATEGORIES:
                category = d["category"]
            if d.get("hiring_intent"):
                hiring_intent = d["hiring_intent"]
            for k in ("author_name", "designation", "company", "job_title", "experience_requirements", "location"):
                if d.get(k) and d[k].lower() not in ("unknown", "n/a", ""):
                    extracted[k] = d[k]
            if d.get("required_skills"):
                merged = list(dict.fromkeys([*(extracted["required_skills"] or []), *d["required_skills"]]))
                extracted["required_skills"] = merged[:15]
        except (LLMNotConfiguredError, LLMQuotaError, asyncio.TimeoutError, Exception):
            pass

    user_skills_low = {s.lower().strip() for s in (profile.get("skills") or []) if s}
    req_skills = extracted.get("required_skills") or []
    matching = [s for s in req_skills if s.lower().strip() in user_skills_low]
    missing = [s for s in req_skills if s.lower().strip() not in user_skills_low]

    if req_skills:
        skill_ratio = len(matching) / max(1, len(req_skills))
    elif category != "IRRELEVANT":
        skill_ratio = 0.5
    else:
        skill_ratio = 0.1

    elig_check = analyze_experience_eligibility(extracted.get("job_title") or "", raw_text, extracted.get("experience_requirements") or "")
    fresher_bonus = 10 if elig_check.get("freshers_eligible") or elig_check.get("zero_to_one_eligible") else 0
    if elig_check.get("min_years_required", 0) >= 3.0 and not elig_check.get("freshers_eligible"):
        fresher_bonus = -20

    # Priority 5: Lightweight public official company contact lookup when no email was pasted in the post
    company_official_contacts: List[Dict[str, Any]] = []
    app_u = extracted.get("application_url") or ""
    non_company_hosts = ("linkedin.com", "github.com", "news.ycombinator.com", "remotive.com", "arbeitnow.com", "greenhouse.io", "lever.co", "bit.ly", "t.co", "youtube.com")
    if allow_company_crawl and not extracted.get("public_email") and app_u.startswith("http") and not any(h in app_u.lower() for h in non_company_hosts):
        try:
            res_contacts = await asyncio.wait_for(_crawl_company_public_contacts(app_u, extracted.get("company") or "Company"), timeout=5.0)
            company_official_contacts = res_contacts.get("team_contacts") or []
            if company_official_contacts:
                top_c = company_official_contacts[0]
                extracted["public_email"] = top_c.get("email", "")
                st_lbl = top_c.get("email_verification_status") or ""
                extracted["email_status"] = "Verified" if st_lbl == "Verified" else "Publicly available but unverified"
        except Exception:
            pass

    intent_bonus = 20 if category in ("CONFIRMED_OPENING", "ACTIVE_HIRING", "FRESHER_HIRING", "RECRUITER_NETWORKING", "FUTURE_COLLABORATION", "TALENT_POOL") else 10
    if category == "IRRELEVANT":
        intent_bonus = 0
    relevance_score = max(0, min(100, round(skill_ratio * 65) + intent_bonus + fresher_bonus))
    if elig_check.get("min_years_required", 0) >= 4.0 and not elig_check.get("freshers_eligible"):
        relevance_score = min(relevance_score, 25)

    strat = _select_first_contact_strategy(category, extracted, relevance_score, matching, missing, elig_check=elig_check)
    msgs = _build_post_messages(profile, extracted, category, matching, missing, raw_text, strat)

    if category == "IRRELEVANT" or strat["recommended_strategy"] == "Skip" or relevance_score < 35:
        default_status = "SKIPPED"
    elif relevance_score >= 60:
        default_status = "RECOMMENDED"
    else:
        default_status = "NEEDS_REVIEW"

    cand_jobs = ctx.get("cand_jobs")
    if cand_jobs is None:
        user_jobs = db.select_all("jobs", user_id=user_id)
        if conversation_id:
            c_row = db.get_conversation(user_id, conversation_id)
            c_jids = set(((c_row or {}).get("workflow_state") or {}).get("job_ids") or [])
            cand_jobs = [j for j in user_jobs if j["id"] in c_jids]
        else:
            cand_jobs = user_jobs
    linked_job = None
    comp_low = (extracted.get("company") or "").lower()
    for j in cand_jobs:
        if comp_low and comp_low not in ("see author profile", "unknown company", "see hiring thread", "") and comp_low in (j.get("company") or "").lower():
            linked_job = j
            break
    if not linked_job and matching:
        for j in cand_jobs:
            j_skills = {s.lower() for s in (j.get("required_skills") or [])}
            if any(m.lower() in j_skills for m in matching):
                linked_job = j
                break

    now = utc_now()
    fresh_bucket, fresh_hours = classify_freshness(post_date or now[:10])
    # Deduplicate by canonical post_url + conversation_id
    existing_rows = ctx.get("existing_rows")
    if existing_rows is None:
        existing_rows = db.select_all("saved_searches", user_id=user_id)
    canon_post = _canonical_url(post_url) if post_url else ""
    existing_match = None
    for er in existing_rows:
        if er.get("query") == HR_RADAR_QUERY_TAG:
            ef = er.get("filters") or {}
            if ef.get("conversation_id") == (conversation_id or "") and (
                (canon_post and _canonical_url(ef.get("post_url", "")) == canon_post)
                or (raw_text[:120] and ef.get("raw_text", "")[:120] == raw_text[:120])
            ):
                existing_match = er
                break

    existing_status = (existing_match.get("filters") or {}).get("approval_status", "") if existing_match else ""
    final_status = existing_status if existing_status in ("APPROVED", "REJECTED", "ACTION_COMPLETED") else default_status

    post_id = existing_match["id"] if existing_match else str(uuid.uuid4())
    li_prof_url = (
        f"https://www.linkedin.com/search/results/people/?keywords={quote_plus(extracted['author_name'] + ' ' + extracted['company'])}"
        if extracted["author_name"] not in ("Public Poster (See Source URL)", "")
        else ""
    )
    payload = {
        "conversation_id": conversation_id or "",
        "author_name": extracted["author_name"],
        "designation": extracted["designation"],
        "poster_role_type": strat.get("poster_role_type", "General Contact"),
        "contact_priority_note": strat.get("contact_priority_note", ""),
        "company": extracted["company"],
        "post_date": post_date or "Recent / Public Web",
        "post_freshness": fresh_bucket,
        "freshness_days": round(fresh_hours / 24.0, 1) if fresh_hours is not None else 999,
        "post_url": post_url or "",
        "linkedin_profile_url": li_prof_url,
        "raw_text": raw_text[:4000],
        "category": category,
        "hiring_intent": hiring_intent,
        "job_title": extracted["job_title"],
        "required_skills": req_skills,
        "experience_requirements": extracted["experience_requirements"],
        "eligibility_code": (
            "NOT_ELIGIBLE"
            if elig_check.get("min_years_required", 0) >= 4.0 and not elig_check.get("freshers_eligible")
            else elig_check.get("eligibility_code", "REQUIREMENT_UNKNOWN")
        ),
        "location": extracted["location"],
        "public_email": extracted["public_email"],
        "email_status": extracted["email_status"],
        "company_official_contacts": company_official_contacts[:3],
        "application_url": extracted["application_url"],
        "contact_options": extracted["contact_options"],
        "relevance_score": relevance_score,
        "matching_skills": matching,
        "missing_skills": missing,
        "recommended_strategy": strat["recommended_strategy"],
        "recommended_actions": strat["recommended_actions"],
        "attach_resume": strat["attach_resume"],
        "strategy_explanation": strat["why"],
        "follow_up_strategy": strat["follow_up_strategy"],
        "connection_note": msgs["connection_note"],
        "dm_draft": msgs["dm_draft"],
        "email_draft": msgs["email_draft"],
        "cold_email": msgs["cold_email"],
        "referral_request": msgs["referral_request"],
        "follow_up_message": msgs["follow_up_message"],
        "comment_suggestion": msgs["comment_suggestion"],
        "linked_job_id": linked_job["id"] if linked_job else "",
        "linked_job_title": linked_job.get("title", "") if linked_job else "",
        "linked_job_url": linked_job.get("application_url", "") if linked_job else "",
        "vacancy_status": (
            f"Linked to vacancy: {linked_job.get('title')} @ {linked_job.get('company')}"
            if linked_job
            else "Potential Networking / Signal (No Confirmed Vacancy Linked Yet)"
        ),
        "approval_status": final_status,
        "source_name": source_name,
        "confidence": "High" if (post_url and ("linkedin.com" in post_url or "news.ycombinator.com" in post_url or "github.com" in post_url)) else "Medium",
        "discovered_at": (existing_match.get("filters") or {}).get("discovered_at", now) if existing_match else now,
        "last_verified_at": now,
    }

    # Priority 9 bidirectional linking: update job.match_breakdown.v2_meta with linked HR post
    use_async_sb = db.active_mode == "supabase"
    if linked_job:
        mb = dict(linked_job.get("match_breakdown") or {})
        v2 = dict(mb.get("v2_meta") or {})
        if not v2.get("linked_hr_post_id"):
            v2["linked_hr_post_id"] = post_id
            v2["linked_hr_author"] = extracted["author_name"]
            v2["linked_hr_url"] = post_url or li_prof_url
            mb["v2_meta"] = v2
            if use_async_sb:
                await asyncio.to_thread(db.update_by_id, "jobs", linked_job["id"], user_id, {"match_breakdown": mb})
            else:
                db.update_by_id("jobs", linked_job["id"], user_id, {"match_breakdown": mb})

    save_row = {
        "id": post_id,
        "user_id": user_id,
        "query": HR_RADAR_QUERY_TAG,
        "filters": payload,
        "source_status": {"category": category, "relevance_score": relevance_score},
        "results_count": relevance_score,
        "created_at": now,
    }
    saved = await asyncio.to_thread(db.upsert, "saved_searches", save_row) if use_async_sb else db.upsert("saved_searches", save_row)
    out = _to_hr_radar_view(saved)

    if relevance_score >= 60 and category != "IRRELEVANT" and default_status != "SKIPPED":
        role_display = out["job_title"] or (out["required_skills"][0] + " Opportunity" if out["required_skills"] else "Hiring Signal")
        notif_title = f"HR Radar ({category}): {out['author_name']} — {role_display}"
        seen_notif_titles = ctx.get("seen_notif_titles")
        if seen_notif_titles is None:
            existing_notifs = db.select_all("notifications", user_id=user_id)
            seen_notif_titles = {(n.get("title") or "").lower() for n in existing_notifs}
        if notif_title.lower() not in seen_notif_titles:
            seen_notif_titles.add(notif_title.lower())
            # Priority 11: all 12 explicit notification fields
            notif_msg = (
                f"Title: {role_display} | Company: {out['company']} | HR: {out['author_name']} | "
                f"Posted: {out['post_date']} | Experience: {out['experience_requirements']} | "
                f"Match: {relevance_score}% | Why: {', '.join(matching[:5]) or 'Resume alignment'} | "
                f"Missing: {', '.join(missing[:4]) or 'None'} | "
                f"Post: {out['post_url'] or 'N/A'} | HR Profile: {out['linkedin_profile_url'] or 'N/A'} | "
                f"Apply: {out['application_url'] or out['linked_job_url'] or 'Contact HR first'} | "
                f"Recommended Action: {out['recommended_strategy']}"
            )
            notif_row = {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "title": notif_title[:160],
                "message": notif_msg[:1200],
                "kind": "hr_radar",
                "read": False,
                "action_url": out["post_url"] or out["application_url"] or "/",
                "created_at": utc_now(),
            }
            if use_async_sb:
                await asyncio.to_thread(db.upsert, "notifications", notif_row)
            else:
                db.upsert("notifications", notif_row)
    return out


def _build_skill_queries_from_resume(user_id: str, role_query: str = "", conversation_id: Optional[str] = None) -> List[str]:
    profile = db.select_one("profiles", id=user_id) or {}
    prefs = db.select_one("job_preferences", user_id=user_id) or {}
    resume_sd: Dict[str, Any] = {}
    if conversation_id:
        c = db.get_conversation(user_id, conversation_id)
        if c:
            if c.get("preferences"):
                prefs = {**prefs, **c["preferences"]}
            rid = c.get("resume_id") or (c.get("workflow_state") or {}).get("resume_id")
            if rid:
                r_doc = db.select_one("resumes", id=rid, user_id=user_id)
                resume_sd = (r_doc or {}).get("structured_data") or {}
    if not resume_sd:
        res_all = [r for r in db.select_all("resumes", user_id=user_id, order_by="created_at") if r.get("is_original")]
        if res_all:
            resume_sd = (res_all[0].get("structured_data") or {})

    skills = list(dict.fromkeys([
        str(s).strip() for s in [
            *(resume_sd.get("skills") or []),
            *(resume_sd.get("programming_languages") or []),
            *(resume_sd.get("frameworks") or []),
            *(resume_sd.get("tools") or []),
            *(resume_sd.get("project_technologies") or []),
            *(profile.get("skills") or []),
            *(prefs.get("skills") or []),
        ] if str(s).strip()
    ]))
    roles = list(prefs.get("target_roles") or [])
    if not roles and isinstance(resume_sd.get("_file_meta"), dict):
        roles = list(resume_sd["_file_meta"].get("inferred_roles") or [])
    exp_lvl = (prefs.get("experience_level") or "Fresher").lower()
    is_fresher = any(k in exp_lvl for k in ("fresher", "0", "intern", "entry", "junior", "graduate"))

    queries: List[str] = []
    if role_query.strip():
        queries.append(role_query.strip())
    for r in roles[:3]:
        if r and r not in queries:
            queries.append(f"Fresher {r}" if is_fresher and "fresher" not in r.lower() else r)
            if f"{r} Hiring" not in queries:
                queries.append(f"{r} Hiring")
    for sk in skills[:4]:
        sk_l = sk.lower()
        if sk and not any(sk_l in q.lower() for q in queries):
            if sk_l == "python":
                queries.append("Fresher Python Developer")
            elif sk_l in ("react", "node.js", "mongodb", "express", "mern"):
                queries.append("MERN Stack Developer Hiring")
            elif sk_l in ("machine learning", "ai", "pytorch", "tensorflow", "langchain"):
                queries.append("AI/ML Intern")
            else:
                queries.append(f"{sk} Developer Hiring")
    if is_fresher:
        for default_q in ("Junior Backend Developer", "Graduate Engineer Trainee", "Entry Level Developer"):
            if default_q not in queries:
                queries.append(default_q)
    if not queries:
        queries = ["Python Developer Hiring", "Fresher Python Developer", "MERN Stack Developer Hiring", "Junior Backend Developer"]
    return list(dict.fromkeys(queries))[:6]


def _build_company_hiring_signals(cand_jobs: List[Dict[str, Any]], max_items: int = 8) -> List[Dict[str, Any]]:
    """Derive verified active-hiring signals directly from real discovered job openings (zero fabricated posts)."""
    signals: List[Dict[str, Any]] = []
    seen_companies = set()
    ranked = sorted(cand_jobs, key=lambda j: int(j.get("match_score") or 0), reverse=True)
    for j in ranked:
        comp = (j.get("company") or "").strip()
        url = (j.get("application_url") or "").strip()
        title = (j.get("title") or "").strip()
        if not comp or not url or comp.lower() in seen_companies:
            continue
        seen_companies.add(comp.lower())
        skills_str = ", ".join((j.get("required_skills") or [])[:8])
        loc = j.get("location") or "India"
        exp = j.get("experience_required") or "Entry-level / check listing"
        src = j.get("source") or "Company Career Page"
        raw_text = (
            f"We are hiring for {title} at {comp} ({loc}). "
            f"Experience: {exp}. "
            + (f"Key skills: {skills_str}. " if skills_str else "")
            + f"Official opening discovered via {src}. Apply here: {url}"
        )
        signals.append({
            "author_name": f"{comp} Talent Team",
            "designation": f"Official Hiring Team ({src})",
            "company": comp,
            "post_date": j.get("posted_date") or "",
            "post_url": url,
            "raw_text": raw_text,
            "source_name": "Verified Active Hiring",
        })
        if len(signals) >= max_items:
            break
    return signals


def _sync_hr_signal_to_contacts(
    user_id: str,
    post_view: Dict[str, Any],
    cand_jobs: List[Dict[str, Any]],
    conversation_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Promote real discovered HR/hiring contacts from HR Radar into referral_contacts (deduplicated)."""
    author = (post_view.get("author_name") or "").strip()
    comp = (post_view.get("company") or "").strip()
    if not author or author.startswith("Public Poster") or comp in ("", "See Author Profile", "See Hiring Thread", "Hiring Announcement"):
        return None
    post_url = (post_view.get("post_url") or "").strip()
    li_url = (post_view.get("linkedin_profile_url") or "").strip()
    email = (post_view.get("public_email") or "").strip()
    if not (post_url or li_url or email):
        return None
    # Match to a discovered job at this company when possible
    matched_job = next((j for j in cand_jobs if (j.get("company") or "").strip().lower() == comp.lower()), None)
    existing = db.select_all("referral_contacts", user_id=user_id, filters={"company": comp})
    key = (li_url or email or post_url or author).lower()
    if any((c.get("source_url") or c.get("linkedin_url") or c.get("email") or c.get("name", "")).lower() == key for c in existing):
        return None
    desig = (post_view.get("designation") or "Hiring Team / Recruiter").strip()
    dept = "Talent Acquisition" if any(k in desig.lower() for k in ("recruit", "talent", "hr", "people")) else "Hiring Lead"
    c_rec = db.upsert(
        "referral_contacts",
        {
            "user_id": user_id,
            "job_id": (matched_job or {}).get("id") or post_view.get("linked_job_id") or None,
            "name": author[:80],
            "designation": desig[:120],
            "company": comp[:120],
            "department": dept,
            "linkedin_url": li_url,
            "email": email,
            "email_verification_status": post_view.get("email_status") or ("Publicly listed but unverified" if email else "Unavailable"),
            "relevance_reason": f"Discovered via HR Radar ({post_view.get('source_name', 'Hiring Signal')}) · Category: {post_view.get('category', 'ACTIVE_HIRING')}",
            "source_url": post_url or li_url,
            "approval_status": "pending",
            "created_at": utc_now(),
        },
    )
    if conversation_id and c_rec.get("id"):
        db.append_conv_state_ids(user_id, conversation_id, "contact_ids", [c_rec["id"]])
    return c_rec


async def _fetch_hn_hiring_posts(queries: List[str], limit: int = 14) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    seen = set()
    try:
        async with httpx.AsyncClient(timeout=12.0, headers={"User-Agent": "CareerPilot-V3/1.0"}) as client:
            for q in queries[:3]:
                clean_q = re.sub(r"\bOR\b", " ", q, flags=re.I).strip()
                r = await client.get(
                    "https://hn.algolia.com/api/v1/search_by_date",
                    params={"query": f"{clean_q} hiring", "tags": "comment", "hitsPerPage": 12},
                )
                if r.status_code != 200:
                    continue
                for h in r.json().get("hits") or []:
                    oid = str(h.get("objectID") or "")
                    if not oid or oid in seen:
                        continue
                    seen.add(oid)
                    plain = BeautifulSoup(h.get("comment_text") or "", "lxml").get_text(" ", strip=True)
                    if len(plain) < 40:
                        continue
                    hits.append({
                        "author_name": h.get("author") or "HN Hiring Poster",
                        "designation": "Founder / Engineering Manager / Recruiter",
                        "company": "See Hiring Thread",
                        "post_date": (h.get("created_at") or "")[:10],
                        "post_url": f"https://news.ycombinator.com/item?id={oid}",
                        "raw_text": plain[:2500],
                        "source_name": "HN Hiring Signals",
                    })
                    if len(hits) >= limit:
                        break
                if len(hits) >= limit:
                    break
        return hits, {"source": "HN Hiring Signals", "status": "ok", "discovered": len(hits), "message": f"Fetched {len(hits)} founder/hiring manager post(s)."}
    except Exception as exc:
        return [], {"source": "HN Hiring Signals", "status": "unavailable", "discovered": 0, "message": str(exc)}


async def _fetch_github_hiring_threads(queries: List[str], limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    seen = set()
    try:
        async with httpx.AsyncClient(timeout=12.0, headers={"User-Agent": "CareerPilot-V3/1.0"}) as client:
            for q in queries[:2]:
                parts = re.sub(r"[^a-zA-Z0-9\s]", " ", q).split()
                kw = parts[0] if parts else "python"
                r = await client.get(
                    "https://api.github.com/search/issues",
                    params={"q": f"hiring {kw} state:open", "sort": "updated", "per_page": 10},
                )
                if r.status_code != 200:
                    continue
                for it in r.json().get("items") or []:
                    u = it.get("html_url") or ""
                    if not u or u in seen:
                        continue
                    seen.add(u)
                    title = it.get("title") or ""
                    body = (it.get("body") or "")[:1500]
                    user_info = it.get("user") or {}
                    p_segs = [s for s in urlparse(u).path.split("/") if s]
                    hits.append({
                        "author_name": user_info.get("login") or "GitHub Maintainer",
                        "designation": "Hiring Maintainer / Engineering Lead",
                        "company": p_segs[0] if p_segs else "GitHub Org",
                        "post_date": (it.get("created_at") or "")[:10],
                        "post_url": u,
                        "raw_text": f"{title}\n{body}",
                        "source_name": "GitHub Hiring Signals",
                    })
                    if len(hits) >= limit:
                        break
        return hits, {"source": "GitHub Hiring Signals", "status": "ok", "discovered": len(hits), "message": f"Fetched {len(hits)} open hiring thread(s)."}
    except Exception as exc:
        return [], {"source": "GitHub Hiring Signals", "status": "unavailable", "discovered": 0, "message": str(exc)}


async def _fetch_google_news_hiring_rss(queries: List[str], location: str = "India", limit: int = 8) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    try:
        q0 = re.sub(r"\bOR\b", " ", queries[0] if queries else "python fresher", flags=re.I).strip()
        rss_url = f"https://news.google.com/rss/search?q={quote_plus(f'{q0} hiring fresher {location}')}&hl=en-IN&gl=IN&ceid=IN:en"
        async with httpx.AsyncClient(timeout=10.0, headers=HEADERS, follow_redirects=True) as client:
            r = await client.get(rss_url)
            if r.status_code != 200:
                return [], {"source": "Public Hiring News RSS", "status": "unavailable", "discovered": 0, "message": f"HTTP {r.status_code}"}
        root = ET.fromstring(r.text)
        for item in root.findall(".//item")[:limit]:
            t = item.findtext("title") or ""
            link = item.findtext("link") or ""
            pub = (item.findtext("pubDate") or "")[:16]
            src_el = item.find("source")
            comp = src_el.text if src_el is not None and src_el.text else "Hiring Announcement"
            if t and link:
                hits.append({
                    "author_name": comp,
                    "designation": "Hiring Announcement / Talent Team",
                    "company": comp,
                    "post_date": pub,
                    "post_url": link,
                    "raw_text": t,
                    "source_name": "Public Hiring News RSS",
                })
        return hits, {"source": "Public Hiring News RSS", "status": "ok", "discovered": len(hits), "message": f"Fetched {len(hits)} hiring announcement(s)."}
    except Exception as exc:
        return [], {"source": "Public Hiring News RSS", "status": "unavailable", "discovered": 0, "message": str(exc)}


async def _fetch_linkedin_public_hr_posts(role_query: str, location: str, limit: int = 8) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    st = {"source": "LinkedIn Public Posts Search", "status": "ok", "discovered": 0, "message": ""}
    try:
        q = f'site:linkedin.com/posts ("hiring" OR "freshers" OR "looking to connect") {role_query} {location}'.strip()
        ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(q)}"
        async with httpx.AsyncClient(timeout=5.0, headers=HEADERS, follow_redirects=True) as client:
            r = await client.get(ddg_url)
            if r.status_code != 200:
                st["status"] = "rate_limited"
                st["message"] = f"LinkedIn public post index returned HTTP {r.status_code} (automated search rate-limited; using HN/GitHub/RSS signals)."
                return [], st
            soup = BeautifulSoup(r.text, "lxml")
            for res in soup.select(".result")[:limit]:
                a = res.select_one("a.result__a")
                sn = res.select_one(".result__snippet")
                if not a:
                    continue
                href = a.get("href", "")
                if "uddg=" in href:
                    qs = parse_qs(urlparse(href).query)
                    href = unquote(qs.get("uddg", [href])[0])
                if "linkedin.com/" not in href.lower():
                    continue
                title_txt = a.get_text(" ", strip=True)
                snippet_txt = sn.get_text(" ", strip=True) if sn else ""
                author = title_txt.split(" on LinkedIn:")[0].split(" | ")[0].strip()[:80]
                hits.append({
                    "author_name": author,
                    "post_url": href,
                    "raw_text": f"{title_txt}\n{snippet_txt}",
                    "source_name": "LinkedIn Public Posts Search",
                })
        st["discovered"] = len(hits)
        st["message"] = f"Indexed {len(hits)} public LinkedIn post(s)." if hits else "0 public LinkedIn posts indexed without login."
        return hits, st
    except Exception as exc:
        st["status"] = "restricted"
        st["message"] = f"Public LinkedIn post index restricted/timed out ({type(exc).__name__}); using HN/GitHub/RSS hiring signals."
        return [], st


async def _fetch_saved_search_feeds(user_id: str, limit: int = 8) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    urls = get_saved_search_urls(user_id)
    if not urls:
        return [], {"source": "Saved Search / RSS Feeds", "status": "not_configured", "discovered": 0, "message": "No user-configured saved search URLs added yet."}
    hits: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=HEADERS, follow_redirects=True) as client:
            for u in urls[:5]:
                if "linkedin.com/feed" in u.lower():
                    continue
                try:
                    r = await client.get(u)
                    if r.status_code != 200:
                        continue
                    ct = (r.headers.get("content-type") or "").lower()
                    if "xml" in ct or "rss" in ct or u.lower().endswith(".xml") or "<item>" in r.text[:600]:
                        root = ET.fromstring(r.text)
                        for item in root.findall(".//item")[:limit]:
                            t = item.findtext("title") or ""
                            link = item.findtext("link") or ""
                            desc = BeautifulSoup(item.findtext("description") or "", "lxml").get_text(" ", strip=True)
                            pub = (item.findtext("pubDate") or "")[:16]
                            if t and link:
                                hits.append({
                                    "author_name": urlparse(u).netloc,
                                    "designation": "Saved Feed Poster",
                                    "company": urlparse(u).netloc,
                                    "post_date": pub,
                                    "post_url": link,
                                    "raw_text": f"{t}\n{desc[:1200]}",
                                    "source_name": "Saved Search Feeds",
                                })
                except Exception:
                    continue
        return hits, {"source": "Saved Search / RSS Feeds", "status": "ok", "discovered": len(hits), "message": f"Fetched {len(hits)} item(s) from {len(urls)} configured feed URL(s)."}
    except Exception as exc:
        return [], {"source": "Saved Search / RSS Feeds", "status": "unavailable", "discovered": 0, "message": str(exc)}


async def discover_hr_posts(
    user_id: str,
    role_query: str = "",
    location: str = "India",
    limit: int = 25,
    conversation_id: Optional[str] = None,
    use_llm: bool = False,
    allow_company_crawl: bool = False,
) -> Dict[str, Any]:
    """Automated skill-based HR Radar discovery across accessible public hiring signal streams (zero manual pasting)."""
    queries = _build_skill_queries_from_resume(user_id, role_query, conversation_id)
    (hn_hits, hn_st), (gh_hits, gh_st), (rss_hits, rss_st), (li_hits, li_st), (saved_hits, saved_st) = await asyncio.gather(
        _fetch_hn_hiring_posts(queries, limit=min(18, max(8, limit // 2))),
        _fetch_github_hiring_threads(queries, limit=min(12, max(6, limit // 3))),
        _fetch_google_news_hiring_rss(queries, location, limit=8),
        _fetch_linkedin_public_hr_posts(queries[0] if queries else "Python", location, limit=8),
        _fetch_saved_search_feeds(user_id, limit=8),
    )

    # Pre-fetch shared user profile, conversation resume, jobs, existing HR rows, and notifications once for the whole batch
    profile = db.select_one("profiles", id=user_id) or {}
    conv = db.get_conversation(user_id, conversation_id) if conversation_id else None
    rid = (conv or {}).get("resume_id")
    if rid:
        r_doc = db.select_one("resumes", id=rid, user_id=user_id)
        sd = (r_doc or {}).get("structured_data") or {}
        if sd.get("skills"):
            profile = {**profile, "skills": sd.get("skills"), "projects": sd.get("projects") or profile.get("projects", [])}
    user_jobs = db.select_all("jobs", user_id=user_id)
    if conversation_id:
        c_jids = set(((conv or {}).get("workflow_state") or {}).get("job_ids") or [])
        cand_jobs = [j for j in user_jobs if j["id"] in c_jids]
    else:
        cand_jobs = user_jobs

    # Derive real active-hiring signals directly from discovered company openings
    company_signals = _build_company_hiring_signals(cand_jobs, max_items=min(10, max(4, limit // 2)))
    company_st = {
        "source": "Verified Active Hiring",
        "status": "ok",
        "discovered": len(company_signals),
        "message": f"Linked {len(company_signals)} active hiring signal(s) from discovered company openings.",
    }
    all_hits = [*company_signals, *saved_hits, *li_hits, *hn_hits, *gh_hits, *rss_hits]
    source_statuses = [company_st, li_st, hn_st, gh_st, rss_st]
    if saved_st.get("status") != "not_configured":
        source_statuses.append(saved_st)
    existing_rows = db.select_all("saved_searches", user_id=user_id)
    existing_notifs = db.select_all("notifications", user_id=user_id)
    prefetched_ctx = {
        "profile": profile,
        "cand_jobs": cand_jobs,
        "existing_rows": existing_rows,
        "seen_notif_titles": {(n.get("title") or "").lower() for n in existing_notifs},
    }

    target_cap = max(5, min(50, limit))
    seen_u = set()
    selected_hits: List[Dict[str, Any]] = []
    for hit in all_hits:
        cu = _canonical_url(hit.get("post_url", ""))
        if cu and cu in seen_u:
            continue
        if cu:
            seen_u.add(cu)
        selected_hits.append(hit)
        if len(selected_hits) >= target_cap:
            break

    async def _run_hit(hit: Dict[str, Any]) -> Dict[str, Any]:
        return await analyze_hr_post(
            user_id=user_id,
            raw_text=hit.get("raw_text", ""),
            post_url=hit.get("post_url", ""),
            author_name=hit.get("author_name", ""),
            designation=hit.get("designation", ""),
            company=hit.get("company", ""),
            post_date=hit.get("post_date", ""),
            source_name=hit.get("source_name", "Public Hiring Signal"),
            conversation_id=conversation_id,
            use_llm=use_llm,
            allow_company_crawl=allow_company_crawl,
            prefetched_ctx=prefetched_ctx,
        )

    if db.active_mode == "supabase" and len(selected_hits) > 1:
        sem = asyncio.Semaphore(5)

        async def _bounded_hit(h: Dict[str, Any]) -> Dict[str, Any]:
            async with sem:
                return await _run_hit(h)

        raw_posts = await asyncio.gather(*[_bounded_hit(h) for h in selected_hits], return_exceptions=True)
        analyzed_posts = [p for p in raw_posts if isinstance(p, dict)]
    else:
        analyzed_posts = [await _run_hit(h) for h in selected_hits]

    relevant_posts: List[Dict[str, Any]] = []
    rejected_count = 0
    synced_contacts = 0
    for post in analyzed_posts:
        if post.get("approval_status") in ("SKIPPED", "REJECTED") or post.get("category") == "IRRELEVANT":
            rejected_count += 1
        else:
            relevant_posts.append(post)
            try:
                c_saved = _sync_hr_signal_to_contacts(user_id, post, cand_jobs, conversation_id=conversation_id)
                if c_saved:
                    synced_contacts += 1
            except Exception:
                pass

    try:
        record_linkedin_sync_status(user_id, ok=True)
    except Exception:
        pass

    return {
        "posts": analyzed_posts,
        "count": len(analyzed_posts),
        "discovered_count": len(all_hits),
        "accessible_count": len(analyzed_posts),
        "relevant_count": len(relevant_posts),
        "synced_contacts_count": synced_contacts,
        "rejected_count": rejected_count,
        "queries_used": queries,
        "source_statuses": source_statuses,
        "source_status": source_statuses[0],
    }


def update_hr_post_approval(user_id: str, post_id: str, status: str) -> Optional[Dict[str, Any]]:
    row = db.select_one("saved_searches", id=post_id, user_id=user_id, query=HR_RADAR_QUERY_TAG)
    if not row:
        return None
    f = dict(row.get("filters") or {})
    clean_st = (status or "NEEDS_REVIEW").upper()
    if clean_st == "APPROVED" and f.get("category") == "IRRELEVANT":
        clean_st = "NEEDS_REVIEW"
    f["approval_status"] = clean_st
    f["last_verified_at"] = utc_now()
    saved = db.upsert("saved_searches", {**row, "filters": f})
    return _to_hr_radar_view(saved)

