import asyncio
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from ..database import db, merge_effective_preferences, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError
from .job_hunter import run_job_hunter
from .job_matcher import compute_batch_summary, score_jobs_for_user
from .company_researcher import research_company_and_contacts
from .resume_customizer import customize_resume_for_job
from .outreach_agent import generate_outreach_drafts, recommend_job_outreach_strategy
from .interview_coach import generate_interview_prep_kit
from .hr_radar import analyze_hr_post, discover_hr_posts, list_hr_radar_posts
from .application_prep import generate_application_package


SEARCH_RUN_PREFIX = "__SEARCH_RUN__:"

SEARCH_RUN_STAGE_DEFS = [
    ("resume", "Reading uploaded resume"),
    ("skills", "Extracting skills & projects"),
    ("preferences", "Loading saved preferences"),
    ("discover", "Discovering relevant opportunities"),
    ("descriptions", "Checking job descriptions"),
    ("match", "Matching jobs against profile"),
    ("rank", "Ranking opportunities"),
    ("save", "Saving results"),
]


def _make_search_run_idempotency_key(user_id: str, conversation_id: str, command: str) -> str:
    norm = re.sub(r"\s+", " ", (command or "").strip().lower())
    return hashlib.sha256(f"{user_id}|{conversation_id}|{norm}".encode("utf-8")).hexdigest()[:24]


def _persist_search_run_record(user_id: str, run: Dict[str, Any]) -> Dict[str, Any]:
    run_id = run["run_id"]
    now = utc_now()
    run["updated_at"] = now
    db.upsert(
        "saved_searches",
        {
            "id": run_id,
            "user_id": user_id,
            "query": f"{SEARCH_RUN_PREFIX}{run_id}",
            "filters": run,
            "source_status": run.get("source_statuses") or [],
            "results_count": int(run.get("results_count") or 0),
            "created_at": run.get("started_at") or now,
        },
    )
    return run


def create_search_run(user_id: str, conversation_id: str, command: str) -> Dict[str, Any]:
    now = utc_now()
    run_id = str(uuid.uuid4())
    run: Dict[str, Any] = {
        "type": "search_run",
        "run_id": run_id,
        "conversation_id": conversation_id or "",
        "idempotency_key": _make_search_run_idempotency_key(user_id, conversation_id or "", command),
        "status": "running",
        "command": (command or "")[:240],
        "resume_id": "",
        "resume_version": 1,
        "resume_filename": "",
        "skills_used": [],
        "roles_used": [],
        "location": "",
        "results_count": 0,
        "strong_matches": 0,
        "good_matches": 0,
        "other_matches": 0,
        "hr_signals": 0,
        "duplicates_flagged": 0,
        "excluded_count": 0,
        "error": "",
        "started_at": now,
        "updated_at": now,
        "completed_at": "",
        "stages": [
            {"key": k, "label": lbl, "status": "pending", "detail": "", "updated_at": ""}
            for k, lbl in SEARCH_RUN_STAGE_DEFS
        ],
    }
    return _persist_search_run_record(user_id, run)


def set_search_run_stage(user_id: str, run: Dict[str, Any], key: str, status: str, detail: str = "") -> Dict[str, Any]:
    now = utc_now()
    for st in run.get("stages") or []:
        if st.get("key") == key:
            st["status"] = status
            if detail:
                st["detail"] = detail
            st["updated_at"] = now
            break
    return _persist_search_run_record(user_id, run)


def _reconcile_stale_search_run(user_id: str, run: Dict[str, Any], max_age_seconds: int = 150) -> Dict[str, Any]:
    """Convert abandoned 'running' runs (e.g. after server sleep/restart) into clean retryable 'failed' state."""
    if not isinstance(run, dict) or run.get("status") != "running":
        return run
    updated = str(run.get("updated_at") or run.get("started_at") or "")
    try:
        st_dt = datetime.fromisoformat(updated.replace("Z", "+00:00"))
        if (datetime.now(timezone.utc) - st_dt).total_seconds() > max_age_seconds:
            run = dict(run)
            run["status"] = "failed"
            run["error"] = "Search was interrupted because the server restarted or went to sleep. Click Retry to run again."
            run["completed_at"] = utc_now()
            for st in run.get("stages") or []:
                if st.get("status") == "running":
                    st["status"] = "failed"
                    st["detail"] = "Interrupted — retry available."
            _persist_search_run_record(user_id, run)
    except Exception:
        pass
    return run


def get_search_run(user_id: str, run_id: str) -> Optional[Dict[str, Any]]:
    row = db.select_one("saved_searches", id=run_id, user_id=user_id)
    if not row or not str(row.get("query") or "").startswith(SEARCH_RUN_PREFIX):
        return None
    f = row.get("filters")
    if not isinstance(f, dict) or f.get("type") != "search_run":
        return None
    return _reconcile_stale_search_run(user_id, f)


def get_latest_search_run(user_id: str, conversation_id: str) -> Optional[Dict[str, Any]]:
    rows = db.select_all("saved_searches", user_id=user_id, order_by="created_at")
    for row in rows:
        if not str(row.get("query") or "").startswith(SEARCH_RUN_PREFIX):
            continue
        f = row.get("filters") or {}
        if isinstance(f, dict) and f.get("type") == "search_run":
            if not conversation_id or f.get("conversation_id") == conversation_id:
                return _reconcile_stale_search_run(user_id, f)
    return None


def find_inflight_search_run(user_id: str, idempotency_key: str, max_age_seconds: int = 90) -> Optional[Dict[str, Any]]:
    rows = db.select_all("saved_searches", user_id=user_id, order_by="created_at")
    now_dt = datetime.now(timezone.utc)
    for row in rows:
        if not str(row.get("query") or "").startswith(SEARCH_RUN_PREFIX):
            continue
        f = row.get("filters") or {}
        if not isinstance(f, dict) or f.get("type") != "search_run":
            continue
        if f.get("idempotency_key") != idempotency_key or f.get("status") != "running":
            continue
        started = str(f.get("updated_at") or f.get("started_at") or "")
        try:
            st_dt = datetime.fromisoformat(started.replace("Z", "+00:00"))
            if (now_dt - st_dt).total_seconds() <= max_age_seconds:
                return f
        except Exception:
            continue
    return None


def _log_activity(user_id: str, agent_name: str, command: str, status: str = "running", progress: int = 10, summary: str = "") -> str:
    aid = str(uuid.uuid4())
    db.upsert(
        "agent_activities",
        {
            "id": aid,
            "user_id": user_id,
            "agent_name": agent_name,
            "command": command,
            "status": status,
            "progress": progress,
            "summary": summary,
            "started_at": utc_now(),
        },
    )
    return aid


def _finish_activity(aid: str, user_id: str, status: str, summary: str, details: Dict[str, Any] = None) -> None:
    db.update_by_id(
        "agent_activities",
        aid,
        user_id,
        {
            "status": status,
            "progress": 100 if status == "completed" else 0,
            "summary": summary,
            "details": details or {},
            "completed_at": utc_now(),
        },
    )


async def _run_db(fn, *args, **kwargs):
    if db.active_mode == "supabase":
        return await asyncio.to_thread(fn, *args, **kwargs)
    return fn(*args, **kwargs)


def _heuristic_parse_command(command: str) -> Dict[str, Any]:
    low = command.lower().strip()
    count_m = re.search(r"\b(\d{1,2})\b", low)
    count = int(count_m.group(1)) if count_m else 20

    loc_probe = re.sub(r"\b(?:posted\s+)?(?:in\s+(?:the\s+)?|from\s+|within\s+|over\s+the\s+)?(?:(?:last|past|within)\s*\d+\s*(?:days?|hours?|hrs?)|(?:last\s+)?24h)\b", " ", command, flags=re.I)
    loc = ""
    loc_m = re.search(r"\bin\s+([a-zA-Z\s,]+?)(?:\s+with|\s+for|\.|,|$)", loc_probe, re.I)
    if loc_m:
        loc = loc_m.group(1).strip()

    if any(k in low for k in ("analyze this linkedin", "analyze this hr post", "analyze post", "looking to connect with")):
        return {"intent": "hr_radar_analyze", "params": {"raw_text": command}}
    if any(k in low for k in ("hr professional", "recruiters looking", "hr radar", "hr post", "hiring post", "posting about hiring")):
        role = re.sub(r"@?careerpilot", "", command, flags=re.I)
        role = re.sub(r"\b(find|hr|professionals?|recruiters?|posting|about|hiring|looking|for|freshers?|developers?)\b", " ", role, flags=re.I)
        role = re.sub(r"\s+", " ", role).strip(" .,") or "Python Developer OR MERN OR Data Analyst"
        return {"intent": "hr_radar_discover", "params": {"role_query": role, "location": loc or "India"}}
    if any(k in low for k in ("which hr should i contact", "email hr before applying", "prepare a message according to", "outreach strategy", "should i apply first")):
        return {"intent": "strategy_advice", "params": {"question": command}}
    if any(k in low for k in ("prepare applications for", "prepare top")) and re.search(r"\btop\s*\d+", low):
        top_m = re.search(r"\btop\s*(\d+)", low)
        return {"intent": "batch_prepare_top", "params": {"count": min(20, max(1, int(top_m.group(1)) if top_m else 10))}}
    if ("last 24 hours" in low or "24h" in low or "match score is above" in low or "request a referral" in low or "above 80" in low) and any(k in low for k in ("show", "filter", "list")) and not any(k in low for k in ("find", "search", "discover", "opportunities", "openings")):
        score_m = re.search(r"(?:above|>=?)\s*(\d{2})", low)
        return {
            "intent": "filter_jobs",
            "params": {
                "fresh_24h": "24" in low,
                "min_score": int(score_m.group(1)) if score_m else (80 if "80" in low else 0),
                "referral_only": "referral" in low,
            },
        }
    if any(k in low for k in ("only show", "filter", "exclude jobs", "more than", "less than")) and any(k in low for k in ("remote", "year", "yrs", "experience", "hybrid", "intern", "full")) and not any(k in low for k in ("find", "search", "discover", "opportunities", "openings")):
        max_yrs = None
        ym = re.search(r"more than\s*(\d+)\s*year", low)
        if ym:
            max_yrs = int(ym.group(1))
        wm = "remote" if "remote" in low else ("hybrid" if "hybrid" in low else "")
        return {"intent": "filter_jobs", "params": {"work_mode": wm, "max_years": max_yrs}}
    if any(k in low for k in ("analyze my resume", "review my resume", "resume analysis", "check my resume")):
        return {"intent": "analyze_resume", "params": {}}
    if any(k in low for k in ("research compan", "referral contact", "find contacts", "find hr", "hr email", "more engineer", "another hr", "research my shortlisted")):
        return {"intent": "research_companies", "params": {"find_more": any(k in low for k in ("more", "another", "hr email"))}}
    if any(k in low for k in ("customize", "tailor", "rewrite this resume", "rewrite resume", "resume again", "resume for")):
        return {"intent": "customize_resume", "params": {}}
    if any(k in low for k in ("outreach", "referral email", "linkedin message", "draft email", "cold email", "cold emails")):
        return {"intent": "prepare_outreach", "params": {}}
    if any(k in low for k in ("interview", "mock interview", "prepare me for", "prepare my interview")):
        comp_m = re.search(r"\b(?:at|for)\s+([a-zA-Z0-9\s.&\-]{2,40})$", command, re.I)
        return {"intent": "interview_prep", "params": {"company_hint": comp_m.group(1).strip() if comp_m else ""}}
    if any(k in low for k in ("match jobs", "match my jobs", "score jobs", "score my jobs", "rank jobs", "rank my jobs", "match and rank")) and not any(k in low for k in ("find", "search", "discover", "look for", "recommend", "more jobs", "new jobs")):
        return {"intent": "match_jobs", "params": {}}
    if any(k in low for k in ("find", "search", "discover", "look for", "recommend", "jobs", "openings", "internships", "hiring", "similar jobs", "exclude compan", "more jobs", "new jobs")):
        excl_comp = "exclude" in low and "compan" in low
        # Strip explicit date-window clauses before extracting role or location so "in the last 7 days" never looks like a city
        cmd_no_days = re.sub(r"\b(?:posted\s+)?(?:in\s+(?:the\s+)?|from\s+|within\s+|over\s+the\s+)?(?:(?:last|past|within)\s*\d+\s*(?:days?|hours?|hrs?)|(?:last\s+)?24h)\b", " ", command, flags=re.I)

        # Parse structured long preference-driven prompts (e.g. "Prioritize Python Developer, AI/ML Engineer...") cleanly
        roles_extracted: List[str] = []
        prio_m = re.search(r"prioritiz(?:e|ing)\s+([^.;\n]+)", cmd_no_days, re.I)
        if prio_m:
            raw_roles = re.sub(r"\broles?\b.*$", "", prio_m.group(1), flags=re.I).strip()
            parts = [re.sub(r"^and\s+", "", p.strip(), flags=re.I) for p in re.split(r",|\band\b", raw_roles) if p.strip()]
            roles_extracted = [p for p in parts if p]
            role = roles_extracted[0] if roles_extracted else ""
        elif "saved preferences" in low or "uploaded resume" in low:
            role = ""
        else:
            role = re.sub(r"@?careerpilot", "", cmd_no_days, flags=re.I)
            role = re.sub(r"\bexclude\s+compan(?:y|ies)(?:\s+already\s+shown)?(?:\s+and)?\b", " ", role, flags=re.I)
            role = re.sub(r"\balready\s+shown\b", " ", role, flags=re.I)
            role = re.sub(r"\bwork\s*mode[s]?\s*:[^.;\n]+", " ", role, flags=re.I)
            role = re.sub(r"\btarget\s+industr(?:y|ies)\s*:[^.;\n]+", " ", role, flags=re.I)
            role = re.sub(r"\bin\s+[a-zA-Z\s,–-]+?(?=\s+(?:based\s+on|with|for|prioritiz|match|filter)|\.|$)", " ", role, flags=re.I)
            role = re.sub(r"[.;:]+", " ", role)
            role = re.sub(r"\b(find|me|the|latest|more|new|similar|relevant|friendly|fresher-friendly|requiring|search|for|get|remote|hybrid|onsite|on-site|full[- ]?time|internship|posted|24h|24\s*hours?|filter|by|\d+|0[-–]1\s*years?|1[-–]2\s*years?|2[-–]3\s*years?|years?|fresher[s]?|entry[- ]?level|jobs?|job\s+opportunities|opportunities|openings?)\b", " ", role, flags=re.I)
            role = re.sub(r"^(?:and|with|for|from)\b|\b(?:and|with|for|from)$", " ", role, flags=re.I)
            role = re.sub(r"\s+", " ", role).strip(" .,")
            if len(role.split()) > 5:
                role = " ".join(role.split()[:4])
            # Normalize crisp shorthand like "Python" or "AI/ML" to strong query forms while keeping manual intent
            if role.lower() == "python":
                role = "Python Developer"
            elif role.lower() in ("ai/ml", "ai ml"):
                role = "AI/ML Engineer"

        # Clean location extraction that stops cleanly before "based on" / "with" / "for" / "Filter by"
        clean_loc = ""
        loc_m2 = re.search(r"\bin\s+([a-zA-Z\s,–-]+?)(?:\s+(?:based\s+on|with|for|prioritiz|match|filter)|\.|$)", cmd_no_days, re.I)
        if loc_m2:
            clean_loc = loc_m2.group(1).strip().strip(",")
        else:
            clean_loc = loc
        clean_loc = clean_loc.replace("Pan India", "India").replace("Remote – India", "Remote India")

        if any(k in low for k in ("2-3", "2–3", "3-5", "3–5")):
            exp = "2-3 years" if any(k in low for k in ("2-3", "2–3")) else "3-5 years"
        elif any(k in low for k in ("1-2", "1–2")):
            exp = "1-2 years"
        elif any(k in low for k in ("fresher", "0-1", "0–1", "entry", "junior", "graduate")):
            exp = "fresher"
        elif "intern" in low and "full-time" not in low:
            exp = "internship"
        else:
            exp = ""

        # Work mode parsing: only treat as remote-only when not paired with cities, Pan India, Hybrid, or On-site
        city_words = (
            "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "delhi", "ncr",
            "noida", "gurugram", "gurgaon", "jaipur", "patna", "kolkata", "chennai",
            "ahmedabad", "chandigarh", "lucknow", "indore", "kochi", "pan india",
        )
        wm_clause_m = re.search(r"work\s*mode[s]?:\s*([^.;\n]+)", command, re.I)
        wm = ""
        work_modes_list: List[str] = []
        if wm_clause_m:
            raw_wm = [w.strip().lower() for w in wm_clause_m.group(1).split(",") if w.strip()]
            work_modes_list = raw_wm
            if len(raw_wm) == 1 and raw_wm[0] != "any":
                wm = raw_wm[0]
        elif "remote" in low and not any(c in low for c in city_words) and "hybrid" not in low and "on-site" not in low and "onsite" not in low:
            wm = "remote"
        elif "hybrid" in low and "remote" not in low and "on-site" not in low and "onsite" not in low:
            wm = "hybrid"

        ind_m = re.search(r"target\s+industr(?:y|ies):\s*([^.;\n]+)", command, re.I)
        industries_extracted = [x.strip() for x in ind_m.group(1).split(",") if x.strip()] if ind_m else []

        # Only restrict posted_within_days when user specifies an explicit time window (never for "latest")
        days_m = re.search(r"(?:last|past|within)\s*(\d+)\s*day", low)
        days_w = 1 if ("24h" in low or "24 hour" in low) else (int(days_m.group(1)) if days_m else None)
        return {
            "intent": "find_jobs",
            "params": {
                "role": role,
                "roles": roles_extracted,
                "location": clean_loc,
                "count": min(max(count, 5), 55),
                "experience_level": exp,
                "work_mode": wm,
                "work_modes": work_modes_list,
                "industries": industries_extracted,
                "posted_within_days": days_w,
                "exclude_shown_companies": excl_comp,
            },
        }
    if any(k in low for k in ("match", "score jobs", "rank jobs")):
        return {"intent": "match_jobs", "params": {}}
    return {"intent": "general_chat", "params": {}}


def determine_application_route(job: Dict[str, Any], contacts: List[Dict[str, Any]], resume: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Application Routing Agent: decides Route A (Direct Application) vs Route B (HR / Recruiter Outreach)."""
    url = (job.get("application_url") or "").strip()
    approved_contacts = [c for c in contacts if c.get("approval_status") == "approved"]
    has_direct_url = bool(url.startswith("http"))
    is_restricted_board = any(b in url.lower() for b in ("indeed.com/jobs", "naukri.com/", "wellfound.com/jobs", "foundit.in/srp"))
    direct_available = has_direct_url and not is_restricted_board

    if direct_available and approved_contacts:
        route_type = "Route A + B — Direct Application & Referral Outreach"
    elif direct_available:
        route_type = "Route A — Direct Application"
    else:
        route_type = "Route B — HR / Recruiter Outreach"

    skills = job.get("required_skills") or []
    checklist = [
        f"Review official listing ({job.get('source') or 'Career Page'})",
        f"Attach customized resume: {resume.get('title') if resume else 'Generate & approve tailored PDF/DOCX'}",
    ]
    if skills:
        checklist.append(f"Highlight verified skills matching JD: {', '.join(skills[:5])}")
    if job.get("experience_required"):
        checklist.append(f"Confirm experience fit: {job.get('experience_required')}")
    if approved_contacts:
        checklist.append(f"Send approved outreach to {len(approved_contacts)} contact(s)")

    return {
        "route_type": route_type,
        "direct_available": direct_available,
        "outreach_recommended": (not direct_available) or len(approved_contacts) > 0,
        "checklist": checklist,
    }


async def parse_command(user_id: str, command: str) -> Dict[str, Any]:
    heuristic = _heuristic_parse_command(command)
    if heuristic.get("intent") != "general_chat":
        return heuristic
    prompt = f"""Parse the user's command to @CareerPilot into one intent and parameters.
Intents:
- find_jobs (params: role, location, count, experience_level, work_mode)
- analyze_resume (params: {{}})
- match_jobs (params: {{}})
- research_companies (params: {{}})
- customize_resume (params: {{}})
- prepare_outreach (params: {{}})
- interview_prep (params: {{}})
- general_chat (params: {{}})

Command: "{command}"
Return JSON: {{"intent": "...", "params": {{...}}}}"""
    try:
        res = await asyncio.wait_for(
            llm_service.generate_json(user_id=user_id, prompt=prompt, temperature=0.1),
            timeout=10.0,
        )
        data = res["data"]
        if isinstance(data, dict) and data.get("intent"):
            return data
    except Exception:
        pass
    return heuristic


async def analyze_profile_and_resume(user_id: str, conversation_id: Optional[str] = None) -> Dict[str, Any]:
    aid = await _run_db(_log_activity, user_id, "Resume Analysis Agent", "Analyze uploaded resume & profile", "running", 35, "Extracting skills, projects, keywords, and improvement suggestions...")
    profile = dict(await _run_db(db.select_one, "profiles", id=user_id) or {})
    prefs = await _run_db(db.select_one, "job_preferences", user_id=user_id) or {}
    target_resume = None
    if conversation_id:
        conv = await _run_db(db.get_conversation, user_id, conversation_id)
        if conv:
            if conv.get("preferences"):
                prefs = merge_effective_preferences(prefs, conv["preferences"])
            rid = conv.get("resume_id") or (conv.get("workflow_state") or {}).get("resume_id")
            if rid:
                target_resume = await _run_db(db.select_one, "resumes", id=rid, user_id=user_id)
    if not target_resume:
        resumes = await _run_db(db.select_all, "resumes", user_id=user_id, order_by="created_at")
        originals = [r for r in resumes if r.get("is_original")]
        target_resume = originals[0] if originals else (resumes[0] if resumes else None)

    sd = (target_resume or {}).get("structured_data") or {}
    if not target_resume and not profile.get("skills"):
        await _run_db(_finish_activity, aid, user_id, "failed", "No resume uploaded to analyze.")
        raise ValueError("Please upload your resume first before running profile analysis.")
    if target_resume and len((target_resume.get("extracted_text") or "").strip()) < 40 and not sd.get("skills") and not sd.get("projects"):
        await _run_db(_finish_activity, aid, user_id, "failed", "Uploaded resume text could not be parsed cleanly.")
        raise ValueError("Could not extract readable text from your uploaded resume. Please upload a clean text-based PDF or DOCX.")

    skills = list(dict.fromkeys([*(sd.get("skills") or []), *(profile.get("skills") or [])]))
    from ..services.resume_parser import categorize_skills
    cats = categorize_skills(skills)
    edu_list = sd.get("education") or profile.get("education") or []
    proj_list = sd.get("projects") or profile.get("projects") or []
    exp_list = sd.get("experience") or profile.get("experience") or []
    intern_list = sd.get("internship_experience") or [e for e in exp_list if isinstance(e, dict) and "intern" in str(e.get("title", "")).lower()]
    cert_list = sd.get("certifications") or profile.get("certifications") or []
    proj_techs = sd.get("project_technologies") or list(dict.fromkeys([t for p in proj_list if isinstance(p, dict) for t in (p.get("tech_stack") or [])]))
    primary_degree = (edu_list[0].get("degree") if edu_list and isinstance(edu_list[0], dict) else "")

    pref_skills = list(prefs.get("skills") or [])
    target_roles = list(prefs.get("target_roles") or [])
    lower_skills = {s.lower() for s in skills}
    missing_keywords = [ps for ps in pref_skills if ps.lower() not in lower_skills]

    role_keywords_map = {
        "python": ["FastAPI", "Django", "SQL", "Docker", "REST API", "Pytest"],
        "ai": ["PyTorch", "TensorFlow", "LLM", "RAG", "Scikit-learn", "Python"],
        "ml": ["PyTorch", "Scikit-learn", "Pandas", "NumPy", "SQL"],
        "full stack": ["React", "TypeScript", "Next.js", "Node.js", "PostgreSQL", "Docker"],
        "data": ["SQL", "Pandas", "Python", "Statistics", "Tableau"],
    }
    for r in target_roles:
        rl = r.lower()
        for k, kws in role_keywords_map.items():
            if k in rl:
                for kw in kws:
                    if kw.lower() not in lower_skills and kw not in missing_keywords:
                        missing_keywords.append(kw)

    suggestions: List[str] = []
    if not (sd.get("summary") or profile.get("summary")):
        suggestions.append("Add a concise 2-3 sentence professional summary tailored to your target roles.")
    if missing_keywords:
        suggestions.append(f"If you have real experience with {', '.join(missing_keywords[:5])}, list them explicitly in your skills and project bullets for ATS matching.")
    if not proj_list:
        suggestions.append("Add 2-3 concrete projects with tech stack and specific deliverables.")
    if not suggestions:
        suggestions.append("Your profile covers core skills well. Keep project descriptions concise and outcome-focused.")

    relevant_roles = target_roles or (
        ["Python Developer", "Backend Engineer"] if "python" in lower_skills else ["Software Engineer"]
    )
    pref_comparison = {
        "preference_roles": target_roles,
        "preferred_locations": prefs.get("preferred_locations") or [],
        "experience_level": prefs.get("experience_level") or "entry",
        "matching_preference_skills": [s for s in pref_skills if s.lower() in lower_skills],
        "missing_preference_skills": missing_keywords[:10],
    }

    analysis = {
        "skills_detected": skills,
        "programming_languages": sd.get("programming_languages") or cats["programming_languages"],
        "frameworks": sd.get("frameworks") or cats["frameworks"],
        "tools": sd.get("tools") or cats["tools"],
        "project_technologies": proj_techs,
        "missing_or_weak_keywords": missing_keywords[:12],
        "relevant_job_roles": relevant_roles[:8],
        "resume_improvement_suggestions": suggestions,
        "education": edu_list,
        "degree": primary_degree,
        "experience": exp_list,
        "internship_experience": intern_list,
        "projects": proj_list,
        "certifications": cert_list,
        "technologies": skills[:20],
        "keywords": sd.get("keywords") or cats["keywords"] or skills[:15],
        "preference_comparison": pref_comparison,
        "analyzed_at": utc_now(),
    }

    prompt = f"""Analyze this candidate's ACTUAL resume and job preferences. NEVER invent skills, experience, or education not present in their resume.
Return strict JSON:
{{
  "skills_detected": ["only verified skills from resume"],
  "missing_or_weak_keywords": ["keywords from target roles/preferences not yet visible in resume"],
  "relevant_job_roles": ["matching roles based on their actual background"],
  "resume_improvement_suggestions": ["practical, truthful ATS suggestions"]
}}

PROFILE: {json.dumps({k: profile.get(k) for k in ("headline", "summary", "skills", "experience", "education", "projects", "certifications")})}
PREFERENCES: {json.dumps(prefs)}
RESUME EXCERPT: {(target_resume.get('extracted_text') if target_resume else '')[:4000]}
"""
    try:
        ai_res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="You are a truthful CareerPilot Resume Analysis Agent. Never fabricate skills or experience.",
            temperature=0.2,
        )
        d = ai_res["data"]
        if isinstance(d, dict):
            if d.get("missing_or_weak_keywords"):
                analysis["missing_or_weak_keywords"] = d["missing_or_weak_keywords"][:12]
            if d.get("relevant_job_roles"):
                analysis["relevant_job_roles"] = d["relevant_job_roles"][:8]
            if d.get("resume_improvement_suggestions"):
                analysis["resume_improvement_suggestions"] = d["resume_improvement_suggestions"][:6]
            analysis["analyzed_by"] = f"{ai_res['provider']}:{ai_res['model']}"
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        analysis["analyzed_by"] = "local_analyzer"

    if target_resume:
        sd = dict(target_resume.get("structured_data") or {})
        sd["_analysis"] = analysis
        target_resume = db.update_by_id(
            "resumes",
            target_resume["id"],
            user_id,
            {"structured_data": sd, "status": "analyzed", "updated_at": utc_now()},
        ) or target_resume

    _finish_activity(
        aid,
        user_id,
        "completed",
        f"Profile analyzed: {len(skills)} verified skills, {len(analysis['missing_or_weak_keywords'])} keyword gaps identified.",
        {"skills_count": len(skills), "gaps_count": len(analysis["missing_or_weak_keywords"])},
    )
    return {"analysis": analysis, "resume": target_resume, "profile": profile}


def _auto_title_from_command(command: str) -> str:
    clean = re.sub(r"@?careerpilot", "", command, flags=re.I).strip()
    clean = re.sub(r"^(find|me|search|for|please|get)\s+", "", clean, flags=re.I).strip(" .")
    if not clean:
        return "Job Search Project"
    return (clean[:46] + "...") if len(clean) > 46 else clean.capitalize()


async def handle_careerpilot_command(
    user_id: str,
    command: str,
    context: Optional[Dict[str, Any]] = None,
    conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    ctx = dict(context or {})
    conv_id = conversation_id or ctx.get("conversation_id") or ""
    conv = await _run_db(db.get_conversation, user_id, conv_id) if conv_id else None
    if conv_id and not conv:
        conv = await _run_db(db.create_conversation, user_id, title=_auto_title_from_command(command))
        conv_id = conv["id"]

    # Auto-title new chat on first prompt
    if conv and conv.get("title") in ("New Job Search", "New Chat", ""):
        await _run_db(db.update_conversation, user_id, conv_id, {"title": _auto_title_from_command(command)})

    parsed = await parse_command(user_id, command)
    intent = parsed.get("intent", "general_chat")
    params = parsed.get("params") or {}

    # Deduplicate in-flight identical searches BEFORE persisting a duplicate user/assistant message
    if intent == "find_jobs":
        idem_key = _make_search_run_idempotency_key(user_id, conv_id or "", command)
        existing_run = await _run_db(find_inflight_search_run, user_id, idem_key, max_age_seconds=120)
        if existing_run:
            return {
                "reply": "A matching job search is already running in this conversation.",
                "action_data": {
                    "intent": "find_jobs",
                    "conversation_id": conv_id,
                    "duplicate_prevented": True,
                    "search_run": existing_run,
                },
                "conversation_id": conv_id,
            }

    # Store user message scoped to conversation_id (only after idempotency guard passes)
    await _run_db(
        db.upsert,
        "chat_messages",
        {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "role": "user",
            "content": command,
            "metadata": {"conversation_id": conv_id},
            "created_at": utc_now(),
        },
    )

    master_aid = await _run_db(_log_activity, user_id, "CareerPilot", command, "running", 20, "Understanding command & checking conversation context...")

    all_jobs_user = await _run_db(db.select_all, "jobs", user_id=user_id, order_by="match_score")
    if conv:
        wf = conv.get("workflow_state") or {}
        conv_jids = set(wf.get("job_ids") or [])
        conv_short_ids = set(wf.get("shortlisted_job_ids") or [])
        all_jobs = [j for j in all_jobs_user if j["id"] in conv_jids]
        selected_jobs = [j for j in all_jobs if j["id"] in conv_short_ids or j.get("selected")]
    else:
        all_jobs = all_jobs_user
        selected_jobs = [j for j in all_jobs if j.get("selected")]

    ctx_job_id = ctx.get("selected_job_id")
    ctx_job = db.select_one("jobs", id=ctx_job_id, user_id=user_id) if ctx_job_id else None
    target_jobs = ([ctx_job] if ctx_job else []) or selected_jobs or all_jobs[:3]

    reply = ""
    action_data: Dict[str, Any] = {"intent": intent, "conversation_id": conv_id}

    def _serialize_job_card(j: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": j["id"],
            "title": j.get("title", ""),
            "company": j.get("company", ""),
            "location": j.get("location", ""),
            "work_mode": j.get("work_mode", ""),
            "employment_type": j.get("employment_type", ""),
            "salary": j.get("salary", ""),
            "experience_required": j.get("experience_required", ""),
            "source": j.get("source", ""),
            "posted_date": j.get("posted_date", ""),
            "description": j.get("description", ""),
            "required_skills": j.get("required_skills") or [],
            "match_score": j.get("match_score", 0),
            "match_category": j.get("match_category", ""),
            "match_breakdown": j.get("match_breakdown") or {},
            "matching_skills": j.get("matching_skills") or [],
            "missing_skills": j.get("missing_skills") or [],
            "potential_concerns": j.get("potential_concerns") or [],
            "why_suitable": j.get("why_suitable", ""),
            "application_url": j.get("application_url", ""),
            "selected": bool(j.get("selected", False)),
            "is_duplicate": bool(j.get("is_duplicate", False)),
            "is_expired": bool(j.get("is_expired", False)),
            "application_status": j.get("application_status", "Discovered"),
        }

    active_run: Optional[Dict[str, Any]] = None
    aid1: Optional[str] = None
    aid2: Optional[str] = None
    aid1_done = False
    aid2_done = False

    try:
        if intent == "find_jobs":
            # Inherit conversation's prior search parameters on blank follow-ups like "Find 20 more jobs" / "Exclude shown companies"
            is_followup_more = ("more" in command.lower()) or bool(params.get("exclude_shown_companies"))
            if is_followup_more and conv:
                last_sp = ((conv.get("workflow_state") or {}).get("last_search_params")) or {}
                if last_sp:
                    if not params.get("role") and not params.get("roles"):
                        if last_sp.get("role"):
                            params["role"] = last_sp["role"]
                        if last_sp.get("roles"):
                            params["roles"] = list(last_sp["roles"])
                    if not params.get("location") and last_sp.get("location"):
                        params["location"] = last_sp["location"]
                    if not params.get("experience_level") and last_sp.get("experience_level"):
                        params["experience_level"] = last_sp["experience_level"]
                    if not params.get("work_mode") and not params.get("work_modes"):
                        if last_sp.get("work_mode"):
                            params["work_mode"] = last_sp["work_mode"]
                        if last_sp.get("work_modes"):
                            params["work_modes"] = list(last_sp["work_modes"])
                    if not params.get("industries") and last_sp.get("industries"):
                        params["industries"] = list(last_sp["industries"])

            run = await _run_db(create_search_run, user_id, conv_id or "", command)
            active_run = run
            run = await _run_db(set_search_run_stage, user_id, run, "resume", "completed", "Checked active conversation resume.")
            run = await _run_db(set_search_run_stage, user_id, run, "skills", "completed", "Loaded extracted skills & project stack.")
            run = await _run_db(set_search_run_stage, user_id, run, "preferences", "completed", "Merged saved & conversation preferences.")
            run = await _run_db(set_search_run_stage, user_id, run, "discover", "running", "Querying available job sources...")
            active_run = run

            _finish_activity(master_aid, user_id, "completed", "Initialized CareerPilot AI Team & saved preferences.")
            aid1 = _log_activity(user_id, "Job Hunter", command, "running", 25, "Job Hunter discovering opportunities across available sources...")
            excl_comps = [j.get("company", "") for j in all_jobs] if params.get("exclude_shown_companies") else []
            search_res = await run_job_hunter(
                user_id=user_id,
                role=params.get("role") or "",
                roles=params.get("roles") or None,
                location=params.get("location") or "",
                experience_level=params.get("experience_level") or "",
                work_mode=params.get("work_mode") or "",
                work_modes=params.get("work_modes") or None,
                industries=params.get("industries") or None,
                limit=int(params.get("count") or 20),
                conversation_id=conv_id or None,
                exclude_companies=excl_comps,
                posted_within_days=params.get("posted_within_days"),
            )

            run["resume_id"] = search_res.get("resume_id") or ""
            run["resume_version"] = int(search_res.get("resume_version") or 1)
            run["resume_filename"] = search_res.get("resume_filename") or ""
            run["skills_used"] = search_res.get("skills_used") or []
            run["roles_used"] = search_res.get("roles_used") or []
            run["location"] = search_res.get("location") or ""
            run["source_statuses"] = search_res.get("source_statuses") or []
            run["duplicates_flagged"] = int(search_res.get("duplicates_flagged") or 0)
            run["excluded_count"] = int(search_res.get("excluded_count") or 0)
            run = await _run_db(set_search_run_stage, user_id, run, "discover", "completed", f"Discovered {search_res['total_found']} unique real job(s).")
            run = await _run_db(set_search_run_stage, user_id, run, "descriptions", "completed", f"Checked descriptions ({search_res.get('excluded_count', 0)} filtered).")
            run = await _run_db(set_search_run_stage, user_id, run, "match", "running", "Matching jobs against uploaded resume...")
            active_run = run

            _finish_activity(
                aid1,
                user_id,
                "completed",
                f"Found {search_res['total_found']} unique real jobs ({search_res.get('duplicates_flagged', 0)} duplicates removed, {search_res.get('excluded_count', 0)} ineligible filtered).",
            )
            aid1_done = True

            aid2 = _log_activity(user_id, "Job Matcher", "Score & rank discovered jobs", "running", 65, "Matching and ranking jobs against uploaded resume...")
            new_ids = [j["id"] for j in search_res["jobs"]]
            scored: List[Dict[str, Any]] = []
            resume_notice = ""
            explicit_req_roles = [
                r.strip()
                for r in dict.fromkeys([*(params.get("roles") or []), params.get("role") or ""])
                if isinstance(r, str) and r.strip()
            ]
            if new_ids:
                try:
                    scored = await score_jobs_for_user(
                        user_id,
                        new_ids,
                        conversation_id=conv_id or None,
                        requested_roles=explicit_req_roles or None,
                    )
                    _finish_activity(aid2, user_id, "completed", f"Scored and ranked {len(scored)} unique jobs.")
                    aid2_done = True
                    run = await _run_db(set_search_run_stage, user_id, run, "match", "completed", f"Scored {len(scored)} jobs against resume.")
                except ValueError as resume_err:
                    # Keep genuinely discovered jobs visible even if no resume is uploaded yet; mark unscored honestly
                    resume_notice = str(resume_err)
                    scored = search_res["jobs"]
                    _finish_activity(aid2, user_id, "completed", f"Returned {len(scored)} jobs (unscored — upload resume to compute match scores).")
                    aid2_done = True
                    run = await _run_db(set_search_run_stage, user_id, run, "match", "completed", "Pending resume upload — returned unscored jobs.")
            else:
                _finish_activity(aid2, user_id, "completed", "0 matching jobs returned by Job Hunter.")
                aid2_done = True
                run = await _run_db(set_search_run_stage, user_id, run, "match", "completed", "0 qualifying listings to score.")

            run = await _run_db(set_search_run_stage, user_id, run, "rank", "completed", f"Ranked {len(scored)} opportunities.")
            run = await _run_db(set_search_run_stage, user_id, run, "save", "running", "Saving results & HR signals...")
            active_run = run

            # Automated connected HR Radar discovery bounded tightly within request budget
            aid_shortlist = _log_activity(user_id, "CareerPilot", "Preparing shortlist & HR signals", "running", 88, "Preparing shortlisted candidates & scanning HR Radar...")
            hr_found = 0
            contacts_synced = 0
            try:
                hr_rad = await asyncio.wait_for(
                    discover_hr_posts(
                        user_id=user_id,
                        role_query=params.get("role") or "",
                        location=params.get("location") or "India",
                        limit=12,
                        conversation_id=conv_id or None,
                        use_llm=False,
                        allow_company_crawl=False,
                    ),
                    timeout=8.0,
                )
                hr_found = int(hr_rad.get("relevant_count") or 0)
                contacts_synced = int(hr_rad.get("synced_contacts_count") or 0)
            except Exception:
                pass
            _finish_activity(aid_shortlist, user_id, "completed", f"Shortlist ready ({len(scored)} jobs, {hr_found} HR signal(s), {contacts_synced} contact(s)).")
            try:
                from .job_monitor import ensure_default_monitor_for_conversation
                ensure_default_monitor_for_conversation(user_id, conv_id or None)
            except Exception:
                pass

            # Single authoritative 5-tier counts matching Phase 3 spec:
            # Excellent: 85+, Strong: 70–84, Good: 55–69, Partial: 40–54, Low Relevance: <40
            excellent_m = sum(1 for j in scored if ((j.get("match_breakdown") or {}).get("score_calculated", True)) and j.get("match_score", 0) >= 85)
            strong_only = sum(1 for j in scored if ((j.get("match_breakdown") or {}).get("score_calculated", True)) and 70 <= j.get("match_score", 0) < 85)
            good = sum(1 for j in scored if ((j.get("match_breakdown") or {}).get("score_calculated", True)) and 55 <= j.get("match_score", 0) < 70)
            partial_m = sum(1 for j in scored if ((j.get("match_breakdown") or {}).get("score_calculated", True)) and 40 <= j.get("match_score", 0) < 55)
            low_m = max(0, len(scored) - excellent_m - strong_only - good - partial_m)
            strong = excellent_m + strong_only
            relevant_m = excellent_m + strong_only + good
            other_m = partial_m + low_m

            run["results_count"] = len(scored)
            run["relevant_count"] = relevant_m
            run["raw_retrieved_count"] = int(search_res.get("raw_retrieved_count") or len(scored))
            run["excellent_matches"] = excellent_m
            run["strong_matches"] = strong
            run["good_matches"] = good
            run["partial_matches"] = partial_m
            run["low_matches"] = low_m
            run["other_matches"] = other_m
            run["hr_signals"] = hr_found
            run["contacts_synced"] = contacts_synced
            run["status"] = "completed"
            run["completed_at"] = utc_now()
            run = await _run_db(set_search_run_stage, user_id, run, "save", "completed", f"Saved {len(scored)} unique job(s), {hr_found} HR signal(s), and {contacts_synced} contact(s).")
            active_run = run
            if conv_id:
                await _run_db(
                    db.update_conversation,
                    user_id,
                    conv_id,
                    {
                        "workflow_state": {
                            "last_search_params": {
                                "role": params.get("role") or "",
                                "roles": params.get("roles") or [],
                                "location": params.get("location") or "",
                                "experience_level": params.get("experience_level") or "",
                                "work_mode": params.get("work_mode") or "",
                                "work_modes": params.get("work_modes") or [],
                                "industries": params.get("industries") or [],
                            }
                        }
                    },
                )

            loc_str = f" in **{search_res['location']}**" if search_res["location"] else ""
            resume_note = f"\n\n> **Note:** {resume_notice} Match scores are hidden until a resume is uploaded." if resume_notice else ""
            skills_preview = ", ".join((search_res.get("skills_used") or [])[:6]) or "None specified"

            if len(scored) == 0:
                reply = (
                    f"No matching opportunities were found right now for **{search_res['query']}**{loc_str}.\n\n"
                    f"Try broadening your target locations (e.g., **India** or **Remote India**) or relaxing filters in Preferences, then search again."
                )
                action_data["zero_results"] = True
                action_data["retry_recommended"] = True
                action_data["agent_steps"] = [
                    {"agent": "Job Hunter", "status": "completed", "detail": f"0 eligible listings matched ({search_res.get('excluded_count', 0)} filtered)."},
                    {"agent": "Job Matcher", "status": "completed", "detail": "Skipped scoring (0 qualifying listings)."},
                    {"agent": "HR Radar", "status": "completed", "detail": f"Scanned {hr_found} hiring signal(s)."},
                ]
            else:
                reply = (
                    f"Found **{len(scored)}** relevant opportunities"
                    + (f"{loc_str}" if loc_str else "")
                    + ".\n\n"
                    f"- **Strong / Excellent:** {strong} · **Good:** {good} · **Other:** {other_m}\n"
                    f"- **HR Signals:** {hr_found} · **Contacts Linked:** {contacts_synced}\n"
                    f"- **Skills Used:** {skills_preview}"
                    f"{resume_note}"
                )
                action_data["zero_results"] = False
                action_data["agent_steps"] = [
                    {"agent": "Job Hunter", "status": "completed", "detail": f"Saved {search_res['total_found']} unique listings ({search_res.get('duplicates_flagged', 0)} duplicates removed)."},
                    {"agent": "Job Matcher", "status": "completed", "detail": f"Ranked {len(scored)} jobs ({strong} Strong+, {good} Good)." if not resume_notice else f"Returned {len(scored)} listings."},
                    {"agent": "HR Radar", "status": "completed", "detail": f"Linked {hr_found} hiring signal(s) and {contacts_synced} contact(s)."},
                ]

            action_data["search_run"] = run
            action_data["summary_card"] = {
                "total": len(scored),
                "requested_limit": int(search_res.get("requested_limit") or params.get("count") or 20),
                "relevant_count": relevant_m,
                "raw_retrieved": int(search_res.get("raw_retrieved_count") or len(scored)),
                "excellent_matches": excellent_m,
                "strong_matches": strong,
                "good_matches": good,
                "partial_matches": partial_m,
                "low_matches": low_m,
                "other_matches": other_m,
                "hr_signals": hr_found,
                "contacts_synced": contacts_synced,
                "skills_used": (search_res.get("skills_used") or [])[:8],
                "roles_used": (search_res.get("roles_used") or [])[:5],
                "location": search_res.get("location") or "",
                "resume_filename": search_res.get("resume_filename") or "",
                "resume_version": int(search_res.get("resume_version") or 1),
                "duplicates_flagged": search_res.get("duplicates_flagged", 0),
                "excluded_count": search_res.get("excluded_count", 0),
                "sources_checked": len(search_res.get("source_statuses") or []),
            }

            action_data["jobs_count"] = len(scored)
            action_data["hr_radar_count"] = hr_found
            action_data["route"] = "/"
            action_data["source_statuses"] = search_res["source_statuses"]
            action_data["excluded_jobs"] = search_res.get("excluded_jobs", [])
            action_data["batch_summary"] = compute_batch_summary(
                scored,
                await _run_db(db.select_all, "referral_contacts", user_id=user_id),
                [r for r in await _run_db(db.select_all, "resumes", user_id=user_id) if not r.get("is_original")],
                duplicates_flagged=search_res.get("duplicates_flagged", 0),
                excluded_count=search_res.get("excluded_count", 0),
            )
            action_data["jobs"] = [_serialize_job_card(j) for j in scored[:50]]

        elif intent == "hr_radar_discover":
            aid = _log_activity(user_id, "HR Radar", command, "running", 35, "Searching public HR/recruiter posts...")
            rad_res = await discover_hr_posts(
                user_id=user_id,
                role_query=params.get("role_query") or "Python Developer OR Data Analyst OR MERN",
                location=params.get("location") or "India",
                limit=10,
                conversation_id=conv_id or None,
            )
            _finish_activity(aid, user_id, "completed", f"Discovered {rad_res['count']} public HR/networking post(s).")
            posts = rad_res.get("posts") or []
            if posts:
                lines = [
                    f"- **{p['author_name']}** ({p['category']} · {p['relevance_score']}% match) — *{p['recommended_strategy']}* ([Post]({p['post_url']}))"
                    for p in posts[:8]
                ]
                reply = (
                    f"HR Radar scanned public LinkedIn hiring/networking signals (**{rad_res['count']}** found).\n\n"
                    + "\n".join(lines)
                    + "\n\nOpen the **HR Radar** tab below to review each post, tailored Connection Request / DM / Email drafts, and approve before sending."
                )
            else:
                reply = (
                    f"HR Radar checked public LinkedIn post search ({rad_res['source_status'].get('message', '')}), and 0 matching public posts were indexed right now.\n\n"
                    f"Tip: You can paste any LinkedIn HR post directly into **HR Radar → Analyze LinkedIn Post** or ask `@CareerPilot analyze this LinkedIn HR post: ...`."
                )
            action_data["hr_radar_count"] = len(posts)
            action_data["route"] = "/"

        elif intent == "hr_radar_analyze":
            raw_post = re.sub(r"^.*?analyze\s+(?:this\s+)?(?:linkedin\s+)?(?:hr\s+)?post\s*:?\s*", "", command, flags=re.I).strip() or command
            aid = _log_activity(user_id, "HR Radar", "Analyze HR post & recommend First Contact Strategy", "running", 40)
            post = await analyze_hr_post(user_id=user_id, raw_text=raw_post, conversation_id=conv_id or None)
            _finish_activity(aid, user_id, "awaiting_approval", f"Classified post as {post['category']} ({post['relevance_score']}% relevance).")
            reply = (
                f"**HR Post Analysis ({post['category']}) — {post['relevance_score']}% Relevance**\n\n"
                f"- **Hiring Intent:** {post['hiring_intent']}\n"
                f"- **Matching Skills:** {', '.join(post.get('matching_skills') or []) or 'See details'}\n"
                f"- **Missing Skills (not fabricated):** {', '.join(post.get('missing_skills') or []) or 'None'}\n"
                f"- **Recommended First Contact Strategy:** {post['recommended_strategy']}\n"
                f"- **Next Actions:** {', '.join(post.get('recommended_actions') or [])}\n"
                f"- **Why:** {post['strategy_explanation']}\n\n"
                f"**Prepared Connection Request:**\n> {post['connection_note']}\n\n"
                f"Review DM, Email, Comment, and approve in the **HR Radar** tab."
            )
            action_data["post_id"] = post["id"]
            action_data["route"] = "/"

        elif intent == "strategy_advice":
            sel = target_jobs[0] if target_jobs else None
            if not sel:
                radar_posts = list_hr_radar_posts(user_id, conv_id or None)
                if radar_posts:
                    top_p = radar_posts[0]
                    reply = (
                        f"**Recommended HR Contact First ({top_p['author_name']} — {top_p['category']}):**\n"
                        f"- **Strategy:** {top_p['recommended_strategy']}\n"
                        f"- **Actions:** {', '.join(top_p.get('recommended_actions') or [])}\n"
                        f"- **Explanation:** {top_p['strategy_explanation']}"
                    )
                else:
                    reply = "Discover or select a job (or analyze an HR post) first so I can recommend whether to apply first, email HR first, or ask for a referral."
            else:
                j_contacts = [c for c in db.select_all("referral_contacts", user_id=user_id) if c.get("job_id") == sel["id"] or (c.get("company") or "").lower() == (sel.get("company") or "").lower()]
                st = recommend_job_outreach_strategy(sel, j_contacts)
                top_c = j_contacts[0] if j_contacts else None
                reply = (
                    f"**Decision for {sel['title']} at {sel['company']}: {st['strategy_code']} — {st['strategy_name']}**\n\n"
                    f"- **Apply Before Contacting HR?:** {'Yes' if st['apply_before_contacting_hr'] else 'No — reach out first'}\n"
                    f"- **Email Appropriate?:** {'Yes (' + (top_c.get('email') or 'public address') + ')' if st['email_appropriate'] and top_c else 'Not yet (no verified email — use LinkedIn Connect/DM or apply on portal)'}\n"
                    f"- **Attach Resume?:** {'Yes (tailored PDF)' if st['attach_resume'] else 'Not on initial connection request'}\n"
                    f"- **First Action:** {st['first_action']}\n"
                    f"- **Why:** {st['why']}\n"
                    f"- **No-Response Plan:** {st['no_response_plan']}"
                )
            action_data["route"] = "/"

        elif intent == "batch_prepare_top":
            top_n = min(10, int(params.get("count") or 10))
            candidates = sorted(all_jobs, key=lambda x: x.get("match_score", 0), reverse=True)[:top_n]
            if not candidates:
                reply = "No jobs discovered in this conversation yet. Run a search first (e.g., `@CareerPilot find 30 Python jobs`)."
            else:
                aid = _log_activity(user_id, "CareerPilot", command, "running", 20, f"Preparing packages for top {len(candidates)} jobs...")
                orig_resumes = db.select_all("resumes", user_id=user_id, filters={"is_original": True})
                conv_res_id = (conv or {}).get("resume_id") or ((conv or {}).get("workflow_state") or {}).get("resume_id")
                base_resume = next((r for r in orig_resumes if r["id"] == conv_res_id), None) or (orig_resumes[0] if orig_resumes else None)
                prep_count = 0
                for j in candidates:
                    db.update_by_id("jobs", j["id"], user_id, {"selected": True, "application_status": "Shortlisted"})
                    if conv_id:
                        db.append_conv_state_ids(user_id, conv_id, "shortlisted_job_ids", [j["id"]])
                    comp_res = await research_company_and_contacts(user_id, j, conversation_id=conv_id or None)
                    cust = await customize_resume_for_job(user_id, j, base_resume) if base_resume else None
                    await generate_application_package(user_id, j, cust, comp_res.get("company"))
                    if conv_id and cust:
                        db.append_conv_state_ids(user_id, conv_id, "customized_resume_ids", [cust["id"]])
                    prep_count += 1
                _finish_activity(aid, user_id, "awaiting_approval", f"Prepared top {prep_count} job packages.")
                reply = f"Prepared complete application packages (company research, tailored resumes, cover letters, and form data) for your top **{prep_count}** matching jobs. Review them in **Apply & Status** and **HR & Contacts**."
            action_data["route"] = "/"

        elif intent == "filter_jobs":
            min_s = int(params.get("min_score") or 0)
            fresh_only = bool(params.get("fresh_24h"))
            ref_only = bool(params.get("referral_only"))
            wm_f = (params.get("work_mode") or "").lower()
            max_yrs = params.get("max_years")
            matched_list = []
            for j in all_jobs:
                mb = j.get("match_breakdown") or {}
                v2 = mb.get("v2_meta") or {}
                fb = v2.get("freshness_bucket") or ""
                if min_s and int(j.get("match_score") or 0) < min_s:
                    continue
                if fresh_only and "24 hours" not in fb:
                    continue
                if wm_f and wm_f not in (j.get("work_mode") or "").lower() and wm_f not in (j.get("location") or "").lower():
                    continue
                if max_yrs is not None:
                    m_yr = re.search(r"(\d+)", str(j.get("experience_required") or ""))
                    if m_yr and int(m_yr.group(1)) > max_yrs:
                        continue
                if ref_only:
                    st = recommend_job_outreach_strategy(j, [])
                    if st["strategy_code"] not in ("Strategy C", "Strategy D") and "greenhouse" not in (j.get("source") or "").lower():
                        continue
                matched_list.append(j)
            lines = [
                f"- **{j['title']}** @ {j['company']} — **{j.get('match_score', 0)}%** · {(j.get('match_breakdown') or {}).get('priority_tier', '')} ([Apply]({j.get('application_url')}))"
                for j in matched_list[:15]
            ]
            reply = (
                f"Found **{len(matched_list)}** job(s) matching your filter in this conversation:\n\n"
                + ("\n".join(lines) if lines else "No jobs in this conversation matched all filter criteria cleanly.")
            )
            action_data["jobs"] = [_serialize_job_card(j) for j in matched_list[:30]]
            action_data["route"] = "/"

        elif intent == "analyze_resume":
            res_out = await analyze_profile_and_resume(user_id, conversation_id=conv_id or None)
            an = res_out["analysis"]
            if conv_id:
                await _run_db(db.update_conversation, user_id, conv_id, {"workflow_state": {"analysis": an}})
            reply = (
                f"**Resume & Profile Analysis Completed**\n\n"
                f"- **Skills Detected ({len(an['skills_detected'])}):** {', '.join(an['skills_detected'][:15]) or 'None detected'}\n"
                f"- **Missing / Weak Keywords:** {', '.join(an['missing_or_weak_keywords'][:10]) or 'None'}\n"
                f"- **Relevant Roles:** {', '.join(an['relevant_job_roles'])}\n\n"
                f"**Suggestions:**\n" + "\n".join(f"- {s}" for s in an["resume_improvement_suggestions"])
            )
            action_data["agent_steps"] = [
                {"agent": "Resume Analysis Agent", "status": "completed", "detail": f"Identified {len(an['skills_detected'])} skills and {len(an['missing_or_weak_keywords'])} keyword gaps."},
            ]
            action_data["route"] = "/"

        elif intent == "match_jobs":
            if not all_jobs:
                reply = "No discovered jobs in this conversation yet to score. Click **Retry Search** or ask CareerPilot to find jobs first."
                action_data["zero_results"] = True
                action_data["retry_recommended"] = True
                action_data["route"] = "/"
            else:
                aid = await _run_db(_log_activity, user_id, "Job Matcher", command, "running", 40, "Evaluating jobs against your resume...")
                scored = await score_jobs_for_user(
                    user_id,
                    [j["id"] for j in all_jobs] if conv else None,
                    conversation_id=conv_id or None,
                )
                await _run_db(_finish_activity, aid, user_id, "completed", f"Ranked {len(scored)} jobs.")
                reply = f"Scored and ranked **{len(scored)}** jobs in this conversation against your uploaded resume and preferences."
                action_data["route"] = "/"

        elif intent == "research_companies":
            if not target_jobs:
                reply = "You don't have any discovered or selected jobs in this conversation yet. Try asking CareerPilot to find jobs first!"
            else:
                aid = _log_activity(user_id, "Company Researcher", command, "running", 30, f"Researching {len(target_jobs)} companies & HR contacts...")
                companies_done = 0
                contacts_found = 0
                find_more_flag = bool(params.get("find_more"))
                for j in target_jobs[:6]:
                    res = await research_company_and_contacts(user_id, j, find_more=find_more_flag, conversation_id=conv_id or None)
                    if res.get("company"):
                        companies_done += 1
                    contacts_found += len(res.get("new_contacts") or [])
                _finish_activity(aid, user_id, "awaiting_approval", f"Researched {companies_done} companies and discovered {contacts_found} public HR/referral contacts.")
                reply = (
                    f"Company & HR Researcher finished researching **{companies_done}** company/companies and found **{contacts_found}** new public HR & referral contacts.\n\n"
                    f"Review and click **Approve Contact** directly under each selected job card before generating cold emails."
                )
                action_data["route"] = "/"

        elif intent == "customize_resume":
            if not target_jobs:
                reply = "Please select at least one job in this conversation first before customizing your resume."
            else:
                aid = _log_activity(user_id, "Resume Studio", command, "running", 30, f"Tailoring resume for {len(target_jobs)} selected job(s)...")
                conv_res_id = (conv or {}).get("resume_id") or ((conv or {}).get("workflow_state") or {}).get("resume_id")
                base_resume = db.select_one("resumes", id=conv_res_id, user_id=user_id) if conv_res_id else None
                created = []
                for j in target_jobs[:8]:
                    r = await customize_resume_for_job(user_id, j, base_resume)
                    created.append(r)
                if conv_id and created:
                    db.append_conv_state_ids(user_id, conv_id, "customized_resume_ids", [r["id"] for r in created])
                _finish_activity(aid, user_id, "awaiting_approval", f"Generated {len(created)} tailored resume(s) preserving original formatting.")
                reply = (
                    f"Resume Studio generated **{len(created)}** customized resume version(s) (both PDF and DOCX) without inventing any facts.\n\n"
                    f"Review, edit, download, or approve them right inside this workspace's **Customized Resumes** section."
                )
                action_data["route"] = "/"

        elif intent == "prepare_outreach":
            if conv:
                c_ids = set((conv.get("workflow_state") or {}).get("approved_contact_ids") or [])
                all_c = db.select_all("referral_contacts", user_id=user_id)
                approved_contacts = [c for c in all_c if c["id"] in c_ids or (c["id"] in set((conv.get("workflow_state") or {}).get("contact_ids") or []) and c.get("approval_status") == "approved")]
            else:
                approved_contacts = db.select_all("referral_contacts", user_id=user_id, filters={"approval_status": "approved"})
            if not approved_contacts:
                reply = "No approved HR or referral contacts found in this conversation yet. Approve at least one contact under your selected jobs first."
            else:
                aid = _log_activity(user_id, "Outreach Agent", command, "running", 35, "Generating personalized cold & referral email drafts...")
                drafted = []
                for c in approved_contacts[:8]:
                    job = db.select_one("jobs", id=c.get("job_id"), user_id=user_id) or (target_jobs[0] if target_jobs else None)
                    if not job:
                        continue
                    cust_r = [r for r in db.select_all("resumes", user_id=user_id, filters={"job_id": job["id"]}) if not r.get("is_original")]
                    d = await generate_outreach_drafts(user_id, job, c, cust_r[0] if cust_r else None)
                    drafted.append(d["id"])
                if conv_id and drafted:
                    db.append_conv_state_ids(user_id, conv_id, "outreach_ids", drafted)
                _finish_activity(aid, user_id, "awaiting_approval", f"Drafted {len(drafted)} personalized email package(s) awaiting user approval.")
                reply = (
                    f"Cold Email & Outreach Agent drafted **{len(drafted)}** personalized email + LinkedIn package(s) attached to each job's customized resume.\n\n"
                    f"Review, edit, create Gmail drafts, or explicitly approve & send in the **Cold Email Drafts** tab below."
                )
                action_data["route"] = "/"

        elif intent == "interview_prep":
            comp_hint = (params.get("company_hint") or "").lower()
            chosen_job = None
            if comp_hint and all_jobs:
                chosen_job = next((j for j in all_jobs if comp_hint in (j.get("company") or "").lower()), None)
            chosen_job = chosen_job or (target_jobs[0] if target_jobs else None)
            if not chosen_job:
                reply = "Select or discover a job in this conversation first so I can personalize your interview prep kit!"
            else:
                aid = _log_activity(user_id, "Interview Coach", command, "running", 40, f"Building interview prep kit for {chosen_job['title']}...")
                session = await generate_interview_prep_kit(user_id, chosen_job)
                if conv_id:
                    db.append_conv_state_ids(user_id, conv_id, "interview_ids", [session["id"]])
                _finish_activity(aid, user_id, "completed", f"Prep kit ready for {chosen_job['title']} @ {chosen_job['company']}.")
                reply = (
                    f"Interview Coach created a dedicated preparation kit for **{chosen_job['title']}** at **{chosen_job['company']}**.\n\n"
                    f"Open the **Interview Preparation** tab in this conversation to study Q&A or start a 1-on-1 Mock Interview."
                )
                action_data["session_id"] = session["id"]
                action_data["route"] = "/"

        else:
            profile = db.select_one("profiles", id=user_id) or {}
            prefs = db.select_one("job_preferences", user_id=user_id) or {}
            ctx = context or {}
            sel_job = None
            if ctx.get("selected_job_id"):
                sel_job = db.select_one("jobs", id=ctx["selected_job_id"], user_id=user_id)
            if not sel_job and target_jobs:
                sel_job = target_jobs[0]
            sel_company = (
                db.select_one("companies", user_id=user_id, name=sel_job.get("company", ""))
                if sel_job
                else None
            )
            stats = {
                "jobs": len(all_jobs),
                "shortlisted": len(selected_jobs),
                "companies": len(db.select_all("companies", user_id=user_id)),
                "contacts": len(db.select_all("referral_contacts", user_id=user_id)),
                "current_stage": ctx.get("current_stage", "overview"),
            }
            try:
                res = await llm_service.generate_text(
                    user_id=user_id,
                    prompt=(
                        f"Current workflow stage: {ctx.get('current_stage', 'unknown')} ({ctx.get('current_route', '/')})\n"
                        f"User profile skills: {profile.get('skills', [])}\n"
                        f"User preferences: {prefs}\n"
                        f"Active/Selected Job context: {json.dumps(sel_job) if sel_job else 'None'}\n"
                        f"Active Company context: {json.dumps(sel_company) if sel_company else 'None'}\n"
                        f"Workspace stats: {stats}\n"
                        f"User question: {command}\n\n"
                        "Answer directly and accurately using ONLY the real data above. Do not invent job details, contacts, or match numbers."
                    ),
                    system_instruction="You are CareerPilot AI, a context-aware personal multi-agent career assistant.",
                )
                reply = res["text"]
            except (LLMNotConfiguredError, LLMQuotaError) as exc:
                low_cmd = command.lower()
                if sel_job and ("match" in low_cmd or "%" in low_cmd or "score" in low_cmd):
                    bd = sel_job.get("match_breakdown") or {}
                    sm = bd.get("skills_match") or {}
                    pr = bd.get("project_relevance") or {}
                    ee = bd.get("experience_eligibility") or {}
                    ed = bd.get("education_eligibility") or {}
                    lm = bd.get("location_match") or {}
                    reply = (
                        f"**Match Breakdown for {sel_job.get('title')} at {sel_job.get('company')} ({sel_job.get('match_score')}%):**\n"
                        f"- **Skills Match:** {sm.get('percentage', 'N/A')}% (Matched: {', '.join(sel_job.get('matching_skills') or []) or 'None'})\n"
                        f"- **Project Relevance:** {pr.get('percentage', 'N/A')}% ({', '.join(pr.get('matched_projects') or []) or 'No direct overlap'})\n"
                        f"- **Experience Eligibility:** {ee.get('code', 'CHECK')} (Eligible: {ee.get('eligible', True)})\n"
                        f"- **Education Eligibility:** {ed.get('status', 'Checked')}\n"
                        f"- **Location Match:** {lm.get('label', sel_job.get('location', ''))}\n"
                        f"- **Missing Requirements:** {', '.join(sel_job.get('missing_skills') or []) or 'None'}\n"
                        f"- **Final Score:** {bd.get('final_match_score', sel_job.get('match_score'))}%"
                    )
                elif sel_company and "company" in low_cmd:
                    reply = (
                        f"**{sel_company.get('name')}**\n\n"
                        f"{sel_company.get('overview') or 'Overview not yet gathered.'}\n\n"
                        f"- **Tech Stack:** {', '.join(sel_company.get('tech_stack') or []) or 'Not listed'}"
                    )
                elif "missing skill" in low_cmd or "skill" in low_cmd:
                    ms = sel_job.get("missing_skills", []) if sel_job else []
                    reply = (
                        f"**Your Verified Skills:** {', '.join(profile.get('skills') or []) or 'Upload a resume first'}\n"
                        + (f"\n**Missing Skills for {sel_job.get('title')}:** {', '.join(ms) or 'None'}" if sel_job else "")
                    )
                else:
                    reply = (
                        f"Hello! I'm **CareerPilot**. You are currently at stage **{ctx.get('current_stage', 'Overview')}**.\n\n"
                        f"Commands you can ask anytime:\n"
                        f"- `@CareerPilot find 15 Python Developer jobs in India`\n"
                        f"- `@CareerPilot analyze my resume`\n"
                        f"- `Why did this job get a {sel_job.get('match_score', 75) if sel_job else 75}% match?`\n"
                        f"- `@CareerPilot research companies for my shortlisted jobs`\n"
                        f"- `@CareerPilot prepare me for my technical interview`\n\n"
                        f"_Note: Add a free Gemini API key in Settings for full conversational AI ({exc})._"
                    )

        await _run_db(_finish_activity, master_aid, user_id, "completed", f"Handled command ({intent}).", action_data)
        await _run_db(
            db.upsert,
            "notifications",
            {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "title": f"CareerPilot: {intent.replace('_', ' ').title()}",
                "message": reply.splitlines()[0][:180],
                "kind": "success",
                "read": False,
                "action_url": action_data.get("route", "/"),
                "created_at": utc_now(),
            },
        )
    except Exception as exc:
        await _run_db(_finish_activity, master_aid, user_id, "failed", str(exc))
        if aid1 and not aid1_done:
            await _run_db(_finish_activity, aid1, user_id, "failed", str(exc))
        if aid2 and not aid2_done:
            await _run_db(_finish_activity, aid2, user_id, "failed", str(exc))
        if active_run and active_run.get("status") == "running":
            failed_run = dict(active_run)
            failed_run["status"] = "failed"
            failed_run["error"] = str(exc)
            failed_run["completed_at"] = utc_now()
            err_detail = str(exc)[:160]
            for st in failed_run.get("stages") or []:
                if st.get("status") == "running":
                    st["status"] = "failed"
                    st["detail"] = err_detail
                    st["updated_at"] = failed_run["completed_at"]
            try:
                failed_run = await _run_db(_persist_search_run_record, user_id, failed_run)
            except Exception:
                pass
            action_data["search_run"] = failed_run
        action_data["error"] = str(exc)
        reply = f"CareerPilot encountered an issue: {exc}"

    assistant_msg = await _run_db(
        db.upsert,
        "chat_messages",
        {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "role": "assistant",
            "content": reply,
            "metadata": action_data,
            "created_at": utc_now(),
        },
    )
    return {"message": assistant_msg, "action_data": action_data}
