import asyncio
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple
from ..database import db, merge_effective_preferences, unpack_preferences, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError
from .job_hunter import (
    _match_industries,
    analyze_experience_eligibility,
    check_role_eligibility,
    classify_application_route_url,
    classify_freshness,
    classify_india_eligibility,
)

# Stage B exact scoring weights (total = 100):
# Core technical skills: 30%, Project & practical relevance: 25%, Job role relevance: 20%,
# Experience eligibility: 15%, Education eligibility: 5%, Location/work-mode: 5%.
DEFAULT_PRIORITY_WEIGHTS = {
    "skills": 30,
    "projects": 25,
    "role": 20,
    "eligibility": 15,
    "education": 5,
    "location": 5,
}

# Generic developer tools never earn high technical match scores without core stack overlap
GENERIC_SKILL_TOOLS = {
    "git", "github", "vs code", "vscode", "jira", "agile", "scrum",
    "communication", "teamwork", "problem solving", "ms office", "excel",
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


def get_scoring_weights(user_id: str, saved_rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, int]:
    rows = saved_rows if saved_rows is not None else db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == WEIGHTS_QUERY_TAG), None)
    w = (row or {}).get("filters") or {}
    out = {k: int(w.get(k) if w.get(k) is not None else v) for k, v in DEFAULT_PRIORITY_WEIGHTS.items()}
    if "freshness" in w and w.get("freshness"):
        out["freshness"] = int(w["freshness"])
    return out


def save_scoring_weights(user_id: str, weights: Dict[str, int]) -> Dict[str, int]:
    rows = db.select_all("saved_searches", user_id=user_id)
    row = next((r for r in rows if r.get("query") == WEIGHTS_QUERY_TAG), None)
    allowed_keys = [*DEFAULT_PRIORITY_WEIGHTS.keys(), "freshness"]
    clean: Dict[str, int] = {}
    for k in allowed_keys:
        if k in weights:
            clean[k] = max(0, min(60, int(weights[k])))
        elif k in DEFAULT_PRIORITY_WEIGHTS:
            clean[k] = DEFAULT_PRIORITY_WEIGHTS[k]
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
    """Classify match category purely on resume relevance (separate from freshness)."""
    if is_expired:
        return "Rejected", "Rejected: Expired or closed"
    if not eligible:
        return "Low Relevance", "Low Relevance: Eligibility or role mismatch"
    cat = _categorize_score(score)
    if score >= 85:
        prio = "Priority A: Apply immediately"
    elif score >= 70:
        prio = "Priority A: Strong fit" if ("24 hours" in freshness_bucket or "3 days" in freshness_bucket) else "Priority B: Strong match"
    elif score >= 55:
        prio = "Priority B: Good match"
    elif score >= 40:
        prio = "Priority C: Partial match"
    else:
        prio = "Priority D: Low relevance"
    return cat, prio


def _categorize_score(score: int) -> str:
    if score >= 85:
        return "Excellent Match"
    if score >= 70:
        return "Strong Match"
    if score >= 55:
        return "Good Match"
    if score >= 40:
        return "Partial Match"
    return "Low Relevance"


def evaluate_role_readiness(
    user_id: str,
    resume_id: Optional[str] = None,
    profile_data: Optional[Dict[str, Any]] = None,
    resume_data: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    profile = profile_data if profile_data is not None else (db.select_one("profiles", id=user_id) or {})
    resume = resume_data
    if resume is None:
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


def _compute_project_relevance(projects: List[Any], job_skills: List[str], job_text: str) -> Tuple[int, List[str]]:
    if not projects:
        return 0, []
    matched_proj_names: List[str] = []
    js_low = {s.lower() for s in job_skills if s and s.lower() not in GENERIC_SKILL_TOOLS}
    best_hits = 0
    for p in projects:
        if not isinstance(p, dict):
            continue
        pname = (p.get("name") or "").strip()
        if not pname:
            continue
        ptxt = f"{pname} {p.get('description', '')} {' '.join(p.get('tech_stack') or [])} {' '.join(p.get('bullets') or [])}".lower()
        hits = sum(1 for js in js_low if re.search(r"(?<![a-z0-9])" + re.escape(js) + r"(?![a-z0-9])", ptxt))
        domain_overlap = sum(
            1 for kw in ("python", "fastapi", "django", "flask", "react", "node", "sql", "postgresql", "mongodb", "machine learning", "pytorch", "ai", "ml", "docker", "rest api", "backend", "full stack")
            if kw in ptxt and kw in job_text
        )
        if hits > 0 or domain_overlap > 0:
            matched_proj_names.append(pname[:65])
            best_hits = max(best_hits, hits + domain_overlap)
    if not matched_proj_names:
        return 0, []
    pct = min(100, 48 + len(matched_proj_names) * 14 + best_hits * 8)
    return pct, matched_proj_names[:4]


def _check_education_fit(education: List[Any], job_text: str) -> Tuple[str, bool]:
    deg_txt = " ".join(f"{e.get('degree', '')} {e.get('institution', '')}" for e in (education or []) if isinstance(e, dict)).strip()
    deg_low = deg_txt.lower()
    # Check strictly unrelated mandatory credentials (CA, MBBS, LLB, PhD-only)
    if any(k in job_text for k in ("chartered accountant", "ca mandatory", "mbbs", "b.pharm", "llb required")) and not any(k in deg_low for k in ("chartered", "mbbs", "b.pharm", "llb")):
        return "Mandatory non-CS qualification required", False
    if "phd required" in job_text or "doctorate mandatory" in job_text:
        if "phd" not in deg_low and "doctorate" not in deg_low:
            return "Mandatory PhD requirement exceeds degree", False
    if not education:
        return "Education not listed in resume", True
    cs_terms = ("mca", "computer application", "b.tech", "b.e", "bca", "computer science", "information technology", "bachelor", "master", "m.tech", "b.sc")
    has_tech_deg = any(t in deg_low for t in cs_terms)
    jd_wants_cs = any(t in job_text for t in ("b.tech", "b.e", "mca", "bca", "computer science", "bachelor", "master", "engineering graduate", "it graduate", "any graduate"))
    if has_tech_deg and jd_wants_cs:
        return f"Eligible ({deg_txt[:70]})", True
    if has_tech_deg:
        return f"Technical degree verified ({deg_txt[:70]})", True
    return f"Education listed ({deg_txt[:70]})", True


def deterministic_match(
    job: Dict[str, Any],
    profile: Dict[str, Any],
    prefs: Dict[str, Any],
    weights: Optional[Dict[str, int]] = None,
) -> Dict[str, Any]:
    w = {**DEFAULT_PRIORITY_WEIGHTS, **(weights or {})}
    # Normalize over the 6 core Stage B weights unless freshness weight explicitly passed
    score_keys = ["skills", "projects", "role", "eligibility", "education", "location"]
    total_w = max(1, sum(w.get(k, 0) for k in score_keys))

    all_user_skills = list(dict.fromkeys([
        *(profile.get("skills") or []),
        *(profile.get("programming_languages") or []),
        *(profile.get("frameworks") or []),
        *(profile.get("tools") or []),
        *(profile.get("project_technologies") or []),
    ]))
    # Only include verified resume skills (fallback to prefs skills only if resume skills absent)
    if not all_user_skills:
        all_user_skills = list(dict.fromkeys(prefs.get("skills") or []))
    user_skills = {s.lower().strip() for s in all_user_skills if s}

    job_skills = [s for s in (job.get("required_skills") or []) if s]
    title_raw = (job.get("title") or "").strip()
    desc_raw = (job.get("description") or "").strip()
    job_text = f"{title_raw} {desc_raw}".lower()

    matching: List[str] = []
    missing: List[str] = []
    for js in job_skills:
        if js.lower() in user_skills:
            matching.append(js)
        else:
            missing.append(js)

    for us in all_user_skills:
        if us.lower() not in {m.lower() for m in matching}:
            if re.search(r"(?<![a-z0-9])" + re.escape(us.lower()) + r"(?![a-z0-9])", job_text):
                matching.append(us)

    core_matching = [m for m in matching if m.lower() not in GENERIC_SKILL_TOOLS]
    core_job_skills = [js for js in job_skills if js.lower() not in GENERIC_SKILL_TOOLS]

    # ==============================
    # STAGE A — HARD ELIGIBILITY FILTER
    # ==============================
    pref_locs = [l.lower() for l in (prefs.get("preferred_locations") or ["india"]) if l]
    explicit_intl = any(k in " ".join(pref_locs) for k in ("usa", "united states", "uk", "europe", "germany", "canada", "australia", "international"))
    wants_india = (not explicit_intl) and (
        not pref_locs
        or any(
            k in " ".join(pref_locs)
            for k in (
                "india", "pan india", "bangalore", "bengaluru", "hyderabad", "pune", "mumbai",
                "delhi", "ncr", "noida", "gurugram", "gurgaon", "chennai", "jaipur",
                "ahmedabad", "kolkata", "patna", "chandigarh", "lucknow", "indore", "kochi", "remote",
            )
        )
    )
    india_elig = classify_india_eligibility(job.get("location", ""), title_raw, desc_raw, job.get("source", ""))
    loc_mismatch_fail = bool(wants_india and india_elig["is_international_only"])

    target_roles = [str(r).strip() for r in (prefs.get("target_roles") or []) if str(r).strip()]
    role_ok, role_reject_reason = check_role_eligibility(title_raw, desc_raw, target_roles or None)
    role_mismatch_fail = not role_ok

    elig = analyze_experience_eligibility(title_raw, desc_raw, job.get("experience_required", ""))
    pref_level = (prefs.get("experience_level") or "entry").lower()
    exp_list = profile.get("experience") or []
    intern_list = profile.get("internship_experience") or []
    explicit_mid_senior = any(k in pref_level for k in ("2-3", "2–3", "3-5", "3–5", "mid", "senior", "experienced"))
    explicit_1_2 = any(k in pref_level for k in ("1-2", "1–2"))
    cand_is_fresher = len(exp_list) == 0 or all("intern" in str(e.get("title", "")).lower() for e in exp_list if isinstance(e, dict))
    wants_junior = (not explicit_mid_senior) and (not explicit_1_2) and (
        cand_is_fresher or any(k in pref_level for k in ("fresher", "entry", "intern", "0", "1", "graduate", "junior"))
    )
    mandatory_fail = bool(
        (wants_junior and (
            elig.get("eligibility_code") in ("EXPERIENCE_MANDATORY", "NOT_ELIGIBLE")
            or (elig["min_years_required"] >= 2.5 and not elig["freshers_eligible"])
        ))
        or (explicit_1_2 and elig["min_years_required"] >= 3.5 and not elig["freshers_eligible"])
    )

    edu_status, edu_ok = _check_education_fit(profile.get("education") or [], job_text)
    mandatory_edu_fail = not edu_ok

    # Prevent generic tools (e.g. Git alone) from passing technical role matching
    generic_only_match = (len(core_matching) == 0)

    # ==============================
    # STAGE B — WEIGHTED RELEVANCE SCORING (30 / 25 / 15 / 15 / 10 / 5)
    # ==============================
    # 1. Core technical skills (30%) — prevent inflated 100% from 1–2 tags alone
    if core_job_skills:
        denom = max(3, len(core_job_skills))
        skills_ratio = min(1.0, len(core_matching) / denom)
        if len(core_matching) == len(core_job_skills) and len(core_job_skills) >= 2:
            skills_ratio = min(1.0, skills_ratio + 0.12)
    elif core_matching:
        skills_ratio = min(0.85, len(core_matching) / 5.0)
    else:
        skills_ratio = 0.0
    skills_pct = round(skills_ratio * 100)
    if generic_only_match:
        skills_pct = min(skills_pct, 10 if matching else 0)
        skills_score = round(w["skills"] * (0.08 if matching else 0.0))
    else:
        skills_score = round(skills_ratio * w["skills"])

    # 2. Project relevance (25%)
    proj_pct, matched_projects = _compute_project_relevance(profile.get("projects") or [], job_skills, job_text)
    if role_mismatch_fail or generic_only_match:
        proj_pct = min(proj_pct, 15) if matched_projects else 0
    proj_score = round((proj_pct / 100.0) * w["projects"])

    # 3. Role / title relevance (15%)
    title_low = title_raw.lower()
    t_roles_low = [r.lower() for r in target_roles]
    if role_mismatch_fail:
        role_score = 0
    elif not t_roles_low or any(tr in title_low for tr in t_roles_low):
        role_score = w["role"] if len(core_matching) >= 1 else round(w["role"] * 0.45)
    elif any(any(word in title_low for word in tr.split() if len(word) > 2) for tr in t_roles_low):
        role_score = round(w["role"] * (0.80 if len(core_matching) >= 1 else 0.35))
    else:
        role_score = round(w["role"] * 0.25)

    # 4. Experience eligibility (15%)
    if mandatory_fail:
        elig_score = 0
    elif wants_junior and (elig["freshers_eligible"] or elig["zero_to_one_eligible"]):
        elig_score = w["eligibility"]
    elif wants_junior and elig["zero_to_two_eligible"]:
        elig_score = round(w["eligibility"] * 0.72)
    else:
        elig_score = round(w["eligibility"] * 0.65)

    # 5. Education eligibility (10%)
    if mandatory_edu_fail:
        edu_score = 0
    elif "Eligible" in edu_status or "Technical degree verified" in edu_status:
        edu_score = w["education"]
    else:
        edu_score = round(w["education"] * 0.75)

    # 6. Location & work mode preference (5%)
    job_loc = (job.get("location") or "").lower()
    pref_modes_list = [str(m).strip().lower() for m in (prefs.get("work_modes") or []) if str(m).strip() and str(m).strip().lower() != "any"]
    pref_mode = (prefs.get("work_mode") or "any").lower()
    job_mode = (job.get("work_mode") or "").lower()
    if loc_mismatch_fail:
        loc_score = 0
        loc_match_label = f"Outside India ({job.get('location') or 'International'})"
    else:
        loc_score = round(w["location"] * 0.6) if india_elig["is_india_job"] else round(w["location"] * 0.35)
        expanded_pref_locs = list(pref_locs)
        if "bangalore" in pref_locs and "bengaluru" not in expanded_pref_locs:
            expanded_pref_locs.append("bengaluru")
        if "bengaluru" in pref_locs and "bangalore" not in expanded_pref_locs:
            expanded_pref_locs.append("bangalore")
        if "gurgaon" in pref_locs and "gurugram" not in expanded_pref_locs:
            expanded_pref_locs.append("gurugram")
        if "gurugram" in pref_locs and "gurgaon" not in expanded_pref_locs:
            expanded_pref_locs.append("gurgaon")
        if any(pl in job_loc for pl in expanded_pref_locs) or (india_elig["is_india_job"] and india_elig.get("india_priority_rank", 3) <= 1):
            loc_score += round(w["location"] * 0.25)
        elif india_elig["is_remote_open_to_india"]:
            loc_score += round(w["location"] * 0.2)
        if (not pref_modes_list and pref_mode in ("any", "")) or (pref_mode == job_mode) or (job_mode in pref_modes_list):
            loc_score += round(w["location"] * 0.15)
        loc_score = min(w["location"], loc_score)
        loc_match_label = india_elig["eligibility_label"]

    fresh_bucket, age_hours = classify_freshness(job.get("posted_date", ""))

    pref_industries = [str(i).strip() for i in (prefs.get("preferred_industries") or []) if str(i).strip()]
    matched_industries = _match_industries(f"{job.get('company', '')} {title_raw} {desc_raw[:1200]}", pref_industries)
    custom_kws = [k.strip().lower() for k in re.split(r"[,;]+", str(prefs.get("additional_requirements") or "")) if len(k.strip()) >= 2]
    matched_custom_kws = [kw for kw in custom_kws if kw in job_text]

    raw_total = round(((skills_score + proj_score + role_score + elig_score + edu_score + loc_score) / total_w) * 100)
    # Keep bonus realistic (+4 max) so partial matches don't inflate to 85–95%
    bonus = 0
    if matched_industries:
        bonus += min(2, len(matched_industries))
    if matched_custom_kws:
        bonus += min(2, len(matched_custom_kws))
    raw_total += bonus

    # Enforce strict Stage A caps — failed eligibility/role/country/core-skills can NEVER show 86%
    if loc_mismatch_fail:
        raw_total = min(raw_total, 24)
    if role_mismatch_fail:
        raw_total = min(raw_total, 22)
    if mandatory_fail or mandatory_edu_fail:
        raw_total = min(raw_total, 34)
    if generic_only_match:
        raw_total = min(raw_total, 28)
    # Realistic ceiling when some required core skills are missing
    if len(missing) >= 3 and skills_pct < 65:
        raw_total = min(raw_total, 73)
    elif len(missing) >= 1 and skills_pct < 80:
        raw_total = min(raw_total, 84)
    total = max(5, min(97, raw_total))

    why_matches: List[str] = []
    for cm in core_matching[:5]:
        why_matches.append(f"{cm} required — found in resume")
    for mp in matched_projects[:2]:
        why_matches.append(f"Relevant project ({mp}) — found in resume")
    if edu_ok and "Technical degree" in edu_status or "Eligible (" in edu_status:
        why_matches.append(edu_status)
    if not loc_mismatch_fail:
        why_matches.append(f"Location eligible ({loc_match_label})")

    if matched_industries:
        why_matches.append(f"Preferred industry ({', '.join(matched_industries[:2])})")
    if matched_custom_kws:
        why_matches.append(f"Custom keywords matched ({', '.join(matched_custom_kws[:3])})")

    missing_requirements: List[str] = []
    if loc_mismatch_fail:
        missing_requirements.append(f"Country mismatch — {job.get('location') or 'International'} (not India-eligible)")
    if role_mismatch_fail:
        missing_requirements.append(f"Role mismatch — {role_reject_reason}")
    if mandatory_fail:
        missing_requirements.append(f"Experience exceeds fresher/entry profile — requires {elig.get('mandatory_experience') or '3+ years'}")
    elif elig.get("preferred_experience"):
        missing_requirements.append(f"{elig['preferred_experience']} noted — eligibility needs review")
    if mandatory_edu_fail:
        missing_requirements.append(edu_status)
    if generic_only_match:
        missing_requirements.append("Core programming/framework skills required by role — not matched cleanly")
    for ms in missing[:6]:
        missing_requirements.append(f"{ms} — not found in resume")

    concerns = list(missing_requirements)
    if job.get("is_expired"):
        concerns.append("Listing may be expired or closed.")

    eligible = (not mandatory_fail) and (not loc_mismatch_fail) and (not role_mismatch_fail) and (not mandatory_edu_fail)
    cat, priority_tier = _categorize_priority(total, eligible, bool(job.get("is_expired")), fresh_bucket)
    existing_v2 = ((job.get("match_breakdown") or {}).get("v2_meta")) or {}
    is_similar_role = bool(existing_v2.get("is_similar_role")) or "[Similar" in desc_raw

    # Exact 4-tier India-First result grouping
    if is_similar_role or not eligible:
        india_tier = "D. Similar Opportunities"
    elif india_elig["is_india_job"] and total >= 70:
        india_tier = "A. Strong India Matches"
    elif india_elig["is_india_job"]:
        india_tier = "B. Other Relevant Indian Jobs"
    elif india_elig["is_remote_open_to_india"]:
        india_tier = "C. Remote Jobs Open to India"
    else:
        india_tier = "D. Similar Opportunities"

    if job.get("is_expired"):
        wf_stage = "EXPIRED"
    elif not eligible or generic_only_match:
        wf_stage = "REJECTED"
    elif total >= 65:
        wf_stage = "RECOMMENDED"
    elif total >= 45:
        wf_stage = "NEEDS_REVIEW"
    else:
        wf_stage = "SKIPPED"

    v2_meta = {
        **existing_v2,
        "freshness_bucket": fresh_bucket,
        "posted_age_hours": age_hours,
        "eligibility": elig,
        "eligibility_code": elig.get("eligibility_code", "REQUIREMENT_UNKNOWN"),
        "india_eligibility": india_elig,
        "india_tier": india_tier,
        "matched_industries": matched_industries,
        "score_calculated": True,
        "application_route": existing_v2.get("application_route") or classify_application_route_url(job.get("application_url", ""), job.get("source", "")),
        "workflow_stage": wf_stage,
        "stage_a_passed": eligible and not generic_only_match,
    }

    why_summary_bits = [f"[{priority_tier}] Final {total}%"]
    if why_matches:
        why_summary_bits.append("Why matches: " + "; ".join(why_matches[:4]))
    else:
        why_summary_bits.append("Why matches: Minimal overlap with resume")
    if missing_requirements:
        why_summary_bits.append("Missing: " + "; ".join(missing_requirements[:4]))

    return {
        "match_score": total,
        "match_category": cat,
        "match_breakdown": {
            "skills_score": skills_score,
            "projects_score": proj_score,
            "role_score": role_score,
            "eligibility_score": elig_score,
            "education_score": edu_score,
            "location_score": loc_score,
            "weights_used": w,
            "priority_tier": priority_tier,
            "india_tier": india_tier,
            "stage_a_passed": eligible and not generic_only_match,
            "mandatory_eligibility_failed": mandatory_fail,
            "location_mismatch_failed": loc_mismatch_fail,
            "role_mismatch_failed": role_mismatch_fail,
            "skills_match": {"percentage": skills_pct, "matched": core_matching[:12], "all_matched": matching[:12]},
            "project_relevance": {"percentage": proj_pct, "matched_projects": matched_projects},
            "experience_eligibility": {"code": elig.get("eligibility_code"), "eligible": not mandatory_fail, "candidate_fresher": cand_is_fresher, "internship_count": len(intern_list)},
            "education_eligibility": {"status": edu_status, "eligible": edu_ok},
            "location_match": {"label": loc_match_label, "eligible": not loc_mismatch_fail},
            "why_matches": why_matches,
            "missing_requirements": missing_requirements[:10],
            "final_match_score": total,
            "score_calculated": True,
            "matched_industries": matched_industries,
            "v2_meta": v2_meta,
        },
        "why_suitable": " | ".join(why_summary_bits),
        "matching_skills": core_matching[:12] if core_matching else matching[:4],
        "missing_skills": missing[:10],
        "potential_concerns": concerns,
    }


async def _run_db(fn, *args, **kwargs):
    if db.active_mode == "supabase":
        return await asyncio.to_thread(fn, *args, **kwargs)
    return fn(*args, **kwargs)


async def score_jobs_for_user(
    user_id: str,
    job_ids: List[str] = None,
    preferences_override: Dict[str, Any] = None,
    conversation_id: Optional[str] = None,
    resume_id: Optional[str] = None,
    requested_roles: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    profile = dict(await _run_db(db.select_one, "profiles", id=user_id) or {})
    raw_account_prefs = await _run_db(db.select_one, "job_preferences", user_id=user_id) or {}
    prefs = unpack_preferences(preferences_override if preferences_override is not None else raw_account_prefs)

    # Resolve the exact uploaded resume for this conversation / user (never fabricate or silently use stale empty profile)
    target_resume = await _run_db(db.select_one, "resumes", id=resume_id, user_id=user_id) if resume_id else None
    if not target_resume and conversation_id:
        conv = await _run_db(db.get_conversation, user_id, conversation_id)
        if conv:
            if conv.get("preferences") and preferences_override is None:
                prefs = merge_effective_preferences(raw_account_prefs, conv["preferences"])
            rid = conv.get("resume_id") or (conv.get("workflow_state") or {}).get("resume_id")
            if rid:
                target_resume = await _run_db(db.select_one, "resumes", id=rid, user_id=user_id)
    if not target_resume:
        all_res = await _run_db(db.select_all, "resumes", user_id=user_id, order_by="created_at")
        orig = [r for r in all_res if r.get("is_original")]
        target_resume = orig[0] if orig else (all_res[0] if all_res else None)

    clean_requested_roles = [str(r).strip() for r in (requested_roles or []) if str(r).strip()]
    if clean_requested_roles:
        prefs = {**prefs, "target_roles": clean_requested_roles}

    sd = (target_resume or {}).get("structured_data") or {}
    has_parsed_resume = bool(
        target_resume
        and (
            sd.get("skills")
            or sd.get("projects")
            or sd.get("experience")
            or sd.get("education")
            or len((target_resume.get("extracted_text") or "").strip()) >= 80
        )
    )
    if not has_parsed_resume and not (profile.get("skills") or profile.get("projects")):
        raise ValueError("Your resume has not been uploaded or parsed properly yet. Please upload or re-analyze your PDF/DOCX resume first.")

    if sd:
        for field in ("skills", "programming_languages", "frameworks", "tools", "project_technologies", "projects", "experience", "internship_experience", "education", "certifications", "summary", "headline", "location"):
            if sd.get(field):
                profile[field] = sd[field]

    weights = await _run_db(get_scoring_weights, user_id)
    all_jobs = await _run_db(db.select_all, "jobs", user_id=user_id)
    if job_ids is not None:
        target_jobs = [j for j in all_jobs if j["id"] in job_ids]
    elif conversation_id:
        conv = await _run_db(db.get_conversation, user_id, conversation_id)
        conv_jids = set(((conv or {}).get("workflow_state") or {}).get("job_ids") or [])
        target_jobs = [j for j in all_jobs if j["id"] in conv_jids]
    else:
        target_jobs = all_jobs

    if not target_jobs:
        return []

    scored_map: Dict[str, Dict[str, Any]] = {}
    for j in target_jobs:
        scored_map[j["id"]] = deterministic_match(j, profile, prefs, weights=weights)

    # Only ask LLM to enrich qualitative explanation for jobs that passed Stage A gates,
    # and never let LLM claim skills not verified in the candidate's actual resume.
    batch = [j for j in target_jobs if (scored_map[j["id"]]["match_breakdown"] or {}).get("stage_a_passed")][:12]
    resume_skills_low = {
        s.lower().strip()
        for s in [
            *(profile.get("skills") or []),
            *(profile.get("programming_languages") or []),
            *(profile.get("frameworks") or []),
            *(profile.get("tools") or []),
            *(profile.get("project_technologies") or []),
        ]
        if s
    }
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
    if batch:
        prompt = f"""Evaluate candidate fit qualitatively for these jobs. Never fabricate skills.
CANDIDATE: {json.dumps(compact_profile)}
JOBS: {json.dumps(compact_jobs)}
Return JSON with key "matches": [{{ "id": string, "why_suitable": string, "matching_skills": [string], "missing_skills": [string] }}]."""
        try:
            res = await asyncio.wait_for(
                llm_service.generate_json(
                    user_id=user_id,
                    prompt=prompt,
                    system_instruction="You are an honest technical recruiter. Be concise and grounded in the candidate's actual resume.",
                    temperature=0.2,
                ),
                timeout=14.0,
            )
            for item in (res["data"].get("matches") or []):
                jid = item.get("id")
                if jid not in scored_map:
                    continue
                tier = scored_map[jid]["match_breakdown"]["priority_tier"]
                if item.get("why_suitable"):
                    scored_map[jid]["why_suitable"] = f"[{tier}] {item['why_suitable']}"
                if item.get("matching_skills"):
                    verified_llm_skills = [s for s in item["matching_skills"] if str(s).lower().strip() in resume_skills_low]
                    if verified_llm_skills:
                        scored_map[jid]["matching_skills"] = verified_llm_skills[:12]
                if item.get("missing_skills"):
                    scored_map[jid]["missing_skills"] = item["missing_skills"][:10]
        except (LLMNotConfiguredError, LLMQuotaError, Exception):
            pass

    updated_jobs: List[Dict[str, Any]] = []
    if db.active_mode == "supabase" and len(target_jobs) > 1:
        sem = asyncio.Semaphore(6)

        async def _save_score(job_row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            sc = scored_map[job_row["id"]]
            sc["updated_at"] = utc_now()
            async with sem:
                return await asyncio.to_thread(db.update_by_id, "jobs", job_row["id"], user_id, sc)

        saved_list = await asyncio.gather(*[_save_score(j) for j in target_jobs], return_exceptions=True)
        updated_jobs = [r for r in saved_list if isinstance(r, dict)]
    else:
        for j in target_jobs:
            sc = scored_map[j["id"]]
            sc["updated_at"] = utc_now()
            updated = db.update_by_id("jobs", j["id"], user_id, sc)
            if updated:
                updated_jobs.append(updated)
    updated_jobs.sort(key=lambda x: x.get("match_score", 0), reverse=True)
    return updated_jobs

