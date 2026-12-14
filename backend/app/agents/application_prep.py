from typing import Any, Dict, List, Optional
from ..database import db, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError


def _build_verified_form_data(
    profile: Dict[str, Any],
    job: Dict[str, Any],
    cust_resume: Optional[Dict[str, Any]] = None,
    cover_letter: str = "",
) -> Dict[str, Any]:
    s_data = (cust_resume or {}).get("structured_data") or {}
    skills = s_data.get("skills") or profile.get("skills") or []
    projects = s_data.get("projects") or profile.get("projects") or []
    matching = job.get("matching_skills") or skills[:6]

    top_proj_text = ""
    if projects and isinstance(projects[0], dict):
        p = projects[0]
        top_proj_text = f"{p.get('name', 'Key Project')}: {p.get('description', '')[:180]}".strip(": ")
    elif projects and isinstance(projects[0], str):
        top_proj_text = projects[0][:200]

    why_role = (
        f"I am applying for the {job.get('title', 'Role')} position at {job.get('company', 'your company')}. "
        f"My hands-on skills in {', '.join(matching[:5]) if matching else 'software development'} "
        f"align directly with the role requirements."
    )

    return {
        "full_name": profile.get("full_name") or s_data.get("name") or "",
        "email": profile.get("email") or s_data.get("email") or "",
        "phone": profile.get("phone") or s_data.get("phone") or "",
        "location": profile.get("location") or "",
        "linkedin_url": profile.get("linkedin_url") or "",
        "github_url": profile.get("github_url") or "",
        "portfolio_url": profile.get("portfolio_url") or "",
        "headline": profile.get("headline") or "",
        "summary": s_data.get("summary") or profile.get("summary") or "",
        "skills_list": ", ".join(skills[:15]),
        "top_project": top_proj_text,
        "why_this_company_and_role": why_role,
        "cover_letter": cover_letter,
        "target_job_title": job.get("title") or "",
        "target_company": job.get("company") or "",
        "official_application_url": job.get("application_url") or "",
    }


def _fallback_cover_letter(
    profile: Dict[str, Any],
    job: Dict[str, Any],
    cust_resume: Optional[Dict[str, Any]] = None,
    company_row: Optional[Dict[str, Any]] = None,
) -> str:
    name = profile.get("full_name") or "Applicant"
    title = job.get("title") or "Software Role"
    company = job.get("company") or "Hiring Team"
    s_data = (cust_resume or {}).get("structured_data") or {}
    skills = job.get("matching_skills") or s_data.get("skills") or profile.get("skills") or []
    top_skills = ", ".join(skills[:6]) if skills else "software engineering and problem solving"
    projects = s_data.get("projects") or profile.get("projects") or []

    proj_line = ""
    if projects and isinstance(projects[0], dict):
        p = projects[0]
        if p.get("name"):
            proj_line = f"In particular, my work on {p['name']} demonstrates practical experience with {top_skills}."

    comp_line = ""
    if company_row and company_row.get("overview"):
        comp_line = f"I have followed {company}'s work closely and would value the opportunity to contribute to your team."

    return (
        f"Dear {company} Hiring Team,\n\n"
        f"I am writing to express my strong interest in the {title} opening at {company}. "
        f"With verified experience across {top_skills}, I am confident I can make a meaningful contribution from day one.\n\n"
        f"{proj_line + ' ' if proj_line else ''}"
        f"{comp_line or f'I am excited about the chance to bring reliable execution and clean engineering practices to {company}.'}\n\n"
        f"Thank you for considering my application. My tailored resume is ready for your review.\n\n"
        f"Sincerely,\n{name}"
    ).strip()


async def generate_application_package(
    user_id: str,
    job: Dict[str, Any],
    customized_resume: Optional[Dict[str, Any]] = None,
    company_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    profile = db.select_one("profiles", id=user_id) or {}
    if not customized_resume:
        all_resumes = db.select_all("resumes", user_id=user_id)
        customized_resume = next(
            (r for r in all_resumes if r.get("job_id") == job.get("id") and not r.get("is_original")),
            None,
        )

    existing_pkg = ((customized_resume or {}).get("structured_data") or {}).get("_application_package") or {}
    if existing_pkg.get("cover_letter") and existing_pkg.get("form_data"):
        return existing_pkg

    cover_letter = _fallback_cover_letter(profile, job, customized_resume, company_row)
    try:
        s_data = (customized_resume or {}).get("structured_data") or {}
        prompt = f"""Write a concise, natural, honest cover letter (180-240 words, 3 short paragraphs + greeting/signoff) for this job application.
STRICT TRUTHFULNESS RULES:
- Use ONLY skills, projects, education, and experience present in the candidate profile below.
- NEVER invent years of experience, awards, employers, metrics, or skills not listed.

CANDIDATE:
Name: {profile.get('full_name') or 'Candidate'}
Headline: {profile.get('headline') or ''}
Verified Skills: {(s_data.get('skills') or profile.get('skills') or [])[:18]}
Projects: {(s_data.get('projects') or profile.get('projects') or [])[:3]}
Experience: {(s_data.get('experience') or profile.get('experience') or [])[:3]}

TARGET JOB:
Title: {job.get('title')}
Company: {job.get('company')}
Location: {job.get('location')}
Required Skills: {(job.get('required_skills') or [])[:12]}
Job Description: {(job.get('description') or '')[:1400]}
Company Overview: {(company_row or {}).get('overview', '')[:500]}

Return JSON with key "cover_letter": string."""
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="You write concise, sincere, non-robotic application cover letters grounded strictly in verified facts.",
            temperature=0.3,
        )
        candidate_cl = ((res.get("data") or {}).get("cover_letter") or "").strip()
        if len(candidate_cl) > 60:
            cover_letter = candidate_cl
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        pass

    form_data = _build_verified_form_data(profile, job, customized_resume, cover_letter)
    pkg = {
        "cover_letter": cover_letter,
        "form_data": form_data,
        "generated_at": utc_now(),
    }

    if customized_resume and customized_resume.get("id"):
        sd = dict(customized_resume.get("structured_data") or {})
        sd["_application_package"] = pkg
        db.update_by_id("resumes", customized_resume["id"], user_id, {"structured_data": sd})

    return pkg

