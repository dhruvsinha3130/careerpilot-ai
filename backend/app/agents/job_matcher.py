import json
import uuid
from typing import Any, Dict, List, Optional, Tuple
from ..database import db, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError
from .job_hunter import analyze_experience_eligibility, classify_application_route_url, classify_freshness

DEFAULT_PRIORITY_WEIGHTS = {
    "skills": 30,
    "eligibility": 25,
    "freshness": 20,
    "role": 15,
    "location": 10,
}

ROLE_READINESS_CATALOG = {
    "Python Developer": ["Python", "SQL", "Git", "FastAPI", "Django", "Flask", "REST API"],
    "Backend Developer": ["Python", "Node.js", "SQL", "PostgreSQL", "Docker", "REST API", "Redis"],
    "Software Engineer": ["Python", "Java", "JavaScript", "Data Structures", "Algorithms", "Git", "SQL"],
    "MERN Stack Developer": ["MongoDB", "Express", "React", "Node.js", "JavaScript", "TypeScript", "HTML"],
    "Data Analyst": ["SQL", "Python", "Excel", "Power BI", "Tableau", "Pandas", "Data Visualization"],
    "Business Analyst": ["SQL", "Excel", "Power BI", "Reporting", "Business Intelligence", "Communication"],
    "SQL Developer": ["SQL", "PostgreSQL", "MySQL", "DBMS", "Database Design", "Query Optimization"],
    "AI/ML Intern": ["Python", "Machine Learning", "Scikit-learn", "Pandas", "NumPy", "PyTorch", "TensorFlow"],
    "Graduate Engineer Trainee": ["Python", "Java", "SQL", "OOP", "DBMS", "DSA", "Git"],
}

WEIGHTS_QUERY_TAG = "__PRIORITY_WEIGHTS__"


def get_scoring_weights(user_id: str) -> Dict[str, int]:
    rows = db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == WEIGHTS_QUERY_TAG), None)
    w = (row or {}).get("filters") or {}
    return {
        "skills": int(w.get("skills") or DEFAULT_PRIORITY_WEIGHTS["skills"]),
        "eligibility": int(w.get("eligibility") or DEFAULT_PRIORITY_WEIGHTS["eligibility"]),
        "freshness": int(w.get("freshness") or DEFAULT_PRIORITY_WEIGHTS["freshness"]),
        "role": int(w.get("role") or DEFAULT_PRIORITY_WEIGHTS["role"]),
        "location": int(w.get("location") or DEFAULT_PRIORITY_WEIGHTS["location"]),
    }


def save_scoring_weights(user_id: str, weights: Dict[str, int]) -> Dict[str, int]:
    rows = db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == WEIGHTS_QUERY_TAG), None)
    clean = {k: max(0, min(60, int(weights.get(k, DEFAULT_PRIORITY_WEIGHTS[k])))) for k in DEFAULT_PRIORITY_WEIGHTS}
    db.upsert(
        "saved_searches",
        {
            "id": row["id"] if row else str(uuid.uuid4()),
            "user_id": user_id,
            "query": WEIGHTS_QUERY_TAG,
            "filters": clean,
            "source_status": {},
            "results_count": 0,
            "created_at": utc_now(),
        },
    )
    return clean


def _categorize_priority(score: int, eligible: bool, is_expired: bool, freshness_bucket: str) -> Tuple[str, str]:
    if is_expired or not eligible:
        return "Rejected", "Rejected: Not eligible or irrelevant"
    if score >= 80 and ("24 hours" in freshness_bucket or "3 days" in freshness_bucket or score >= 85):
        return "Strong Match", "Priority A: Apply immediately"
    if score >= 65:
        return "Good Match", "Priority B: Strong match"
    if score >= 45:
        return "Potential Match", "Priority C: Potential match"
    return "Low Match", "Priority D: Low relevance"


def _categorize_score(score: int) -> str:
    if score >= 80:
        return "Strong Match"
    if score >= 65:
        return "Good Match"
    if score >= 45:
        return "Similar Opportunity"
    return "Low Match"


def evaluate_role_readiness(user_id: str, resume_id: Optional[str] = None) -> List[Dict[str, Any]]:
    profile = db.select_one("profiles", id=user_id) or {}
    resume = db.select_one("resumes", id=resume_id, user_id=user_id) if resume_id else None
    if not resume:
        res_all = [r for r in db.select_all("resumes", user_id=user_id, order_by="created_at") if r.get("is_original")]
        resume = res_all[0] if res_all else None

    sd = (resume or {}).get("structured_data") or {}
    verified_skills = list(dict.fromkeys([*(sd.get("skills") or []), *(profile.get("skills") or [])]))
    skills_low = {s.lower().strip() for s in verified_skills if s}
    projects = sd.get("projects") or profile.get("projects") or []
    certs = sd.get("certifications") or profile.get("certifications") or []
    exp_list = sd.get("experience") or profile.get("experience") or []
    exp_eligibility = "Experienced" if len(exp_list) >= 2 else ("Fresher / 0–1 years" if not exp_list else "Junior (0–2 years)")

    results: List[Dict[str, Any]] = []
    for role_name, core_skills in ROLE_READINESS_CATALOG.items():
        matched = [s for s in core_skills if s.lower() in skills_low]
        missing = [s for s in core_skills if s.lower() not in skills_low]
        rel_projects = [
            p.get("name") or str(p)[:60]
            for p in projects
            if isinstance(p, dict) and any(m.lower() in json.dumps(p).lower() for m in (matched or [role_name.split()[0]]))
        ]
        readiness = round((len(matched) / max(1, len(core_skills))) * 100)
        improvements = []
        if missing:
            improvements.append(f"Build a small verifiable project or learn core gaps: {', '.join(missing[:3])}")
        if not rel_projects and matched:
            improvements.append(f"Highlight your hands-on {matched[0]} usage inside project bullets without inventing outcomes.")
        results.append({
            "role": role_name,
            "readiness_score": readiness,
            "existing_skills": matched,
            "missing_mandatory_skills": missing,
            "relevant_projects": rel_projects[:3],
            "relevant_certifications": certs[:3],
            "experience_eligibility": exp_eligibility,
            "resume_improvements": improvements,
        })
    results.sort(key=lambda x: x["readiness_score"], reverse=True)
    return results


def compute_batch_summary(
    jobs: List[Dict[str, Any]],
    contacts: List[Dict[str, Any]],
    customized_resumes: List[Dict[str, Any]],
    duplicates_flagged: int = 0,
    excluded_count: int = 0,
) -> Dict[str, Any]:
    fresh_24h = 0
    fresher_elig = 0
    zero_one_elig = 0
    high_match = 0
    manual_verify = 0
    p_counts = {"Priority A": 0, "Priority B": 0, "Priority C": 0, "Priority D": 0, "Rejected": 0}
    cust_jids = {r.get("job_id") for r in customized_resumes if not r.get("is_original") and r.get("job_id")}

    for j in jobs:
        mb = j.get("match_breakdown") or {}
        v2 = mb.get("v2_meta") or {}
        fb = j.get("freshness_bucket") or v2.get("freshness_bucket") or classify_freshness(j.get("posted_date", ""))[0]
        elig = j.get("eligibility") or v2.get("eligibility") or analyze_experience_eligibility(j.get("title", ""), j.get("description", ""), j.get("experience_required", ""))
        if "24 hours" in fb:
            fresh_24h += 1
        if elig.get("freshers_eligible"):
            fresher_elig += 1
        if elig.get("zero_to_one_eligible"):
            zero_one_elig += 1
        if int(j.get("match_score") or 0) >= 75:
            high_match += 1
        pt = mb.get("priority_tier") or ""
        if pt.startswith("Priority A"):
            p_counts["Priority A"] += 1
        elif pt.startswith("Priority B"):
            p_counts["Priority B"] += 1
        elif pt.startswith("Priority C"):
            p_counts["Priority C"] += 1
        elif pt.startswith("Rejected"):
            p_counts["Rejected"] += 1
        else:
            p_counts["Priority D"] += 1
        if not j.get("posted_date") or "unavailable" in fb.lower():
            manual_verify += 1

    return {
        "total_discovered": len(jobs) + duplicates_flagged + excluded_count,
        "total_new": len(jobs),
        "total_duplicates": duplicates_flagged,
        "excluded_count": excluded_count,
        "fresh_jobs_24h": fresh_24h,
        "fresher_eligible": fresher_elig,
        "zero_to_one_eligible": zero_one_elig,
        "high_match_jobs": high_match,
        "hr_contacts_identified": len(contacts),
        "applications_ready": len(cust_jids),
        "manual_verification_required": manual_verify,
        "priority_counts": p_counts,
    }


def deterministic_match(
    job: Dict[str, Any],
    profile: Dict[str, Any],
    prefs: Dict[str, Any],
    weights: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    w = weights or DEFAULT_PRIORITY_WEIGHTS
    total_w = max(1, sum(w.values()))
    user_skills = {s.lower().strip() for s in (profile.get("skills") or []) + (prefs.get("skills") or []) if s}
    job_skills = [s for s in (job.get("required_skills") or []) if s]
    job_text = f"{job.get('title', '')} {job.get('description', '')}".lower()

    matching = []
    missing = []
    for js in job_skills:
        if js.lower() in user_skills:
            matching.append(js)
        else:
            missing.append(js)

    for us in profile.get("skills") or []:
        if us.lower() in job_text and us.lower() not in {m.lower() for m in matching}:
            matching.append(us)

    # 1. Resume skill match (default 30%)
    if job_skills:
        skills_ratio = min(1.0, len(matching) / max(1, len(job_skills)))
    elif matching:
        skills_ratio = min(1.0, len(matching) / 4.0)
    else:
        skills_ratio = 0.35
    skills_score = round(skills_ratio * w["skills"])

    # 2. Fresher / experience eligibility (default 25%) + Mandatory Eligibility Gate
    elig = analyze_experience_eligibility(
        job.get("title", ""),
        job.get("description", ""),
        job.get("experience_required", ""),
    )
    pref_level = (prefs.get("experience_level") or "entry").lower()
    wants_junior = (not any(k in pref_level for k in ("senior", "5+", "4+", "3+"))) or any(
        k in pref_level for k in ("fresher", "entry", "intern", "0", "1", "graduate", "junior")
    )
    mandatory_fail = False
    if wants_junior and (elig.get("eligibility_code") in ("EXPERIENCE_MANDATORY", "NOT_ELIGIBLE") or (elig["min_years_required"] >= 2.5 and not elig["freshers_eligible"])):
        mandatory_fail = True
        elig_score = 0
    elif wants_junior and (elig["freshers_eligible"] or elig["zero_to_one_eligible"]):
        elig_score = w["eligibility"]
    elif wants_junior and elig["zero_to_two_eligible"]:
        elig_score = round(w["eligibility"] * 0.72)
    else:
        elig_score = round(w["eligibility"] * 0.65)

    # 3. Job freshness (default 20%)
    fresh_bucket, age_hours = classify_freshness(job.get("posted_date", ""))
    if age_hours is not None and age_hours <= 24:
        fresh_score = w["freshness"]
    elif age_hours is not None and age_hours <= 72:
        fresh_score = round(w["freshness"] * 0.85)
    elif age_hours is not None and age_hours <= 7 * 24:
        fresh_score = round(w["freshness"] * 0.70)
    elif age_hours is not None and age_hours <= 15 * 24:
        fresh_score = round(w["freshness"] * 0.50)
    elif age_hours is not None and age_hours <= 30 * 24:
        fresh_score = round(w["freshness"] * 0.30)
    elif age_hours is not None:
        fresh_score = round(w["freshness"] * 0.10)
    else:
        fresh_score = round(w["freshness"] * 0.40)

    # 4. Role relevance (default 15%)
    target_roles = [r.lower() for r in (prefs.get("target_roles") or []) if r]
    title_low = (job.get("title") or "").lower()
    if not target_roles or any(tr in title_low for tr in target_roles):
        role_score = w["role"]
    elif any(any(word in title_low for word in tr.split() if len(word) > 2) for tr in target_roles):
        role_score = round(w["role"] * 0.75)
    else:
        role_score = round(w["role"] * 0.35)

    # 5. Location & work mode (default 10%)
    pref_locs = [l.lower() for l in (prefs.get("preferred_locations") or []) if l]
    job_loc = (job.get("location") or "").lower()
    pref_mode = (prefs.get("work_mode") or "any").lower()
    job_mode = (job.get("work_mode") or "").lower()
    loc_score = round(w["location"] * 0.4)
    if not pref_locs or any(pl in job_loc for pl in pref_locs) or "remote" in job_loc:
        loc_score += round(w["location"] * 0.35)
    if pref_mode in ("any", "") or pref_mode == job_mode:
        loc_score += round(w["location"] * 0.25)

    raw_total = round(((skills_score + elig_score + fresh_score + role_score + loc_score) / total_w) * 100)
    if mandatory_fail:
        raw_total = min(raw_total, 42)
    total = max(5, min(99, raw_total))

    concerns = []
    if mandatory_fail:
        concerns.append(f"MANDATORY ELIGIBILITY FAILURE: Requires {elig['mandatory_experience']} (capped from ranking high).")
    elif elig.get("preferred_experience"):
        concerns.append(f"Preferred experience noted ({elig['preferred_experience']}), freshers can still apply.")
    if missing:
        concerns.append(f"Missing or unverified skills in resume: {', '.join(missing[:5])}")
    if job.get("is_expired"):
        concerns.append("Listing may be expired or closed.")

    eligible = not mandatory_fail
    cat, priority_tier = _categorize_priority(total, eligible, bool(job.get("is_expired")), fresh_bucket)
    if job.get("is_expired"):
        wf_stage = "EXPIRED"
    elif mandatory_fail:
        wf_stage = "REJECTED"
    elif total >= 60:
        wf_stage = "RECOMMENDED"
    elif total >= 45:
        wf_stage = "NEEDS_REVIEW"
    else:
        wf_stage = "SKIPPED"

    existing_v2 = ((job.get("match_breakdown") or {}).get("v2_meta")) or {}
    v2_meta = {
        **existing_v2,
        "freshness_bucket": fresh_bucket,
        "posted_age_hours": age_hours,
        "eligibility": elig,
        "eligibility_code": elig.get("eligibility_code", "REQUIREMENT_UNKNOWN"),
        "application_route": existing_v2.get("application_route") or classify_application_route_url(job.get("application_url", ""), job.get("source", "")),
        "workflow_stage": wf_stage,
    }

    return {
        "match_score": total,
        "match_category": cat,
        "match_breakdown": {
            "skills_score": skills_score,
            "eligibility_score": elig_score,
            "freshness_score": fresh_score,
            "role_score": role_score,
            "location_score": loc_score,
            "weights_used": w,
            "priority_tier": priority_tier,
            "mandatory_eligibility_failed": mandatory_fail,
            "v2_meta": v2_meta,
        },
        "why_suitable": (
            f"[{priority_tier}] Skills {skills_score}/{w['skills']}, Eligibility {elig_score}/{w['eligibility']}, "
            f"Freshness {fresh_score}/{w['freshness']} ({fresh_bucket}). Matching: {', '.join(matching[:5]) or 'Role keywords'}."
        ),
        "matching_skills": matching[:12],
        "missing_skills": missing[:10],
        "potential_concerns": concerns,
    }


async def score_jobs_for_user(
    user_id: str,
    job_ids: List[str] = None,
    preferences_override: Dict[str, Any] = None,
) -> List[Dict[str, Any]]:
    profile = db.select_one("profiles", id=user_id) or {}
    prefs = preferences_override if preferences_override is not None else (db.select_one("job_preferences", user_id=user_id) or {})
    weights = get_scoring_weights(user_id)
    all_jobs = db.select_all("jobs", user_id=user_id)
    target_jobs = [j for j in all_jobs if not job_ids or j["id"] in job_ids]

    if not target_jobs:
        return []

    scored_map: Dict[str, Dict[str, Any]] = {}
    for j in target_jobs:
        scored_map[j["id"]] = deterministic_match(j, profile, prefs, weights=weights)

    batch = target_jobs[:12]
    compact_profile = {
        "headline": profile.get("headline"),
        "skills": profile.get("skills", [])[:25],
        "experience": profile.get("experience", [])[:4],
        "projects": profile.get("projects", [])[:4],
        "education": profile.get("education", [])[:2],
        "preferences": prefs,
    }
    compact_jobs = [
        {
            "id": j["id"],
            "title": j["title"],
            "company": j["company"],
            "location": j["location"],
            "work_mode": j["work_mode"],
            "experience_required": j["experience_required"],
            "posted_date": j.get("posted_date", ""),
            "required_skills": j["required_skills"][:12],
            "description": (j.get("description") or "")[:700],
        }
        for j in batch
    ]
    prompt = f"""Evaluate candidate fit qualitatively for these jobs. Never fabricate skills.
CANDIDATE: {json.dumps(compact_profile)}
JOBS: {json.dumps(compact_jobs)}
Return JSON with key "matches": [{{ "id": string, "why_suitable": string, "matching_skills": [string], "missing_skills": [string] }}]."""
    try:
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="You are an honest technical recruiter. Be concise and grounded in the candidate's actual resume.",
            temperature=0.2,
        )
        for item in (res["data"].get("matches") or []):
            jid = item.get("id")
            if jid not in scored_map:
                continue
            tier = scored_map[jid]["match_breakdown"]["priority_tier"]
            if item.get("why_suitable"):
                scored_map[jid]["why_suitable"] = f"[{tier}] {item['why_suitable']}"
            if item.get("matching_skills"):
                scored_map[jid]["matching_skills"] = item["matching_skills"][:12]
            if item.get("missing_skills"):
                scored_map[jid]["missing_skills"] = item["missing_skills"][:10]
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        pass

    updated_jobs: List[Dict[str, Any]] = []
    for j in target_jobs:
        sc = scored_map[j["id"]]
        sc["updated_at"] = utc_now()
        updated = db.update_by_id("jobs", j["id"], user_id, sc)
        if updated:
            updated_jobs.append(updated)
    updated_jobs.sort(key=lambda x: x.get("match_score", 0), reverse=True)
    return updated_jobs

