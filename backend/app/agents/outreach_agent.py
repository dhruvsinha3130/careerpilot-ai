import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from ..database import db, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError

OUTREACH_TRACKER_STATUSES = (
    "Drafted",
    "Connection request sent",
    "Connection accepted",
    "Message sent",
    "Email draft created",
    "Email sent",
    "HR replied",
    "Resume requested",
    "Interview invited",
    "Application submitted",
    "Rejected",
    "No response",
)


def recommend_job_outreach_strategy(
    job: Dict[str, Any],
    contacts: Optional[List[Dict[str, Any]]] = None,
    customized_resume: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Strategy Decision Engine (Strategies A–E) grounded in actual JD, ATS link, and available contacts."""
    contacts = contacts or []
    url = (job.get("application_url") or "").lower()
    desc = (job.get("description") or "").lower()
    src = (job.get("source") or "").lower()

    hr_contacts = [
        c for c in contacts
        if any(k in f"{c.get('department', '')} {c.get('designation', '')}".lower() for k in ("hr", "recruit", "talent", "people", "hiring"))
    ]
    eng_contacts = [c for c in contacts if c not in hr_contacts]
    has_verified_hr_email = any(bool(c.get("email")) for c in hr_contacts)
    is_direct_ats = any(d in url for d in ("greenhouse.io", "lever.co", "ashbyhq", "workday", "smartrecruiters", "bamboohr", "careers"))
    invites_direct_dm = any(k in desc for k in ("send your resume", "dm ", "reach out directly", "email your cv", "contact recruiter"))
    networking_only = any(k in desc for k in ("future collaboration", "talent network", "talent pool", "connect for future"))

    if networking_only and not is_direct_ats:
        return {
            "strategy_code": "Strategy E",
            "strategy_name": "Networking First",
            "why_selected": "The signal invites future collaboration/networking rather than confirming an immediate open requisition.",
            "first_action": "Send a concise LinkedIn connection request referencing shared skills and ask to stay in touch for future roles.",
            "attach_resume": False,
            "apply_before_contacting_hr": False,
            "email_appropriate": has_verified_hr_email,
            "no_response_plan": "Follow up once after 5 business days with a relevant project update; avoid repeated emails.",
        }

    if invites_direct_dm and hr_contacts:
        return {
            "strategy_code": "Strategy B",
            "strategy_name": "HR Contact First",
            "why_selected": "The job/post explicitly invites reaching out to hiring contacts and HR profile evidence is available.",
            "first_action": f"Contact {hr_contacts[0].get('name', 'the recruiter')} with a JD-specific message and tailored resume before formal portal follow-up.",
            "attach_resume": True,
            "apply_before_contacting_hr": False,
            "email_appropriate": has_verified_hr_email,
            "no_response_plan": "Day 3–5: submit official portal application if open and send a polite follow-up referencing your application ID.",
        }

    if eng_contacts and not hr_contacts and not has_verified_hr_email:
        return {
            "strategy_code": "Strategy D",
            "strategy_name": "Referral First",
            "why_selected": "Engineering/team contacts were found while verified recruiter emails are unavailable — a team referral boosts visibility.",
            "first_action": f"Send a short referral inquiry on LinkedIn to {eng_contacts[0].get('name', 'the engineer')} highlighting 1–2 matching projects.",
            "attach_resume": True,
            "apply_before_contacting_hr": False,
            "email_appropriate": bool(eng_contacts[0].get("email")),
            "no_response_plan": "If no reply within 3–4 days, submit your tailored resume directly on the official portal so you don't miss the window.",
        }

    if (hr_contacts or has_verified_hr_email) and url:
        return {
            "strategy_code": "Strategy C",
            "strategy_name": "Apply + HR Outreach",
            "why_selected": f"Official application URL ({src or 'portal'}) AND relevant hiring contact(s) are both available. Applying first then emailing/messaging HR maximizes response rates.",
            "first_action": "Submit your tailored resume via the official portal first, then immediately send the personalized HR outreach referencing your submission.",
            "attach_resume": True,
            "apply_before_contacting_hr": True,
            "email_appropriate": has_verified_hr_email,
            "no_response_plan": "Day 3–5: send polite check-in with customized resume link. Day 7–10: send 1 brief final follow-up.",
        }

    return {
        "strategy_code": "Strategy A",
        "strategy_name": "Apply First",
        "why_selected": "Official application portal is active and verified recruiter contact details are not yet publicly confirmed.",
        "first_action": "Customize your resume + cover letter and submit directly on the official application portal first; run 'Find More Contacts' if you also want referral outreach.",
        "attach_resume": True,
        "apply_before_contacting_hr": True,
        "email_appropriate": False,
        "no_response_plan": "Use HR Radar / Referral Finder over the next 3–5 days to locate a team member for a polite post-application follow-up.",
    }


def build_followup_schedule(base_dt: Optional[datetime] = None) -> List[Dict[str, str]]:
    now = base_dt or datetime.now(timezone.utc)
    return [
        {"stage": "Day 0", "due_date": now.strftime("%Y-%m-%d"), "action": "Initial outreach (approved email or LinkedIn note)."},
        {"stage": "Day 3–5", "due_date": (now + timedelta(days=4)).strftime("%Y-%m-%d"), "action": "Polite 1st follow-up referencing your application & matching skills (requires approval)."},
        {"stage": "Day 7–10", "due_date": (now + timedelta(days=8)).strftime("%Y-%m-%d"), "action": "Brief final follow-up or pivot to alternative referral contact."},
    ]


async def analyze_hr_reply(user_id: str, outreach_id: str, reply_text: str) -> Dict[str, Any]:
    out = db.select_one("outreach_messages", id=outreach_id, user_id=user_id)
    if not out:
        raise ValueError("Outreach record not found.")
    low = (reply_text or "").lower()
    if any(k in low for k in ("interview", "schedule", "call", "meet", "slot", "round")):
        next_status = "Interview invited"
        intent = "Interview Invitation"
        rec_action = "Reply promptly confirming availability, review your job-specific Interview Prep Kit, and run a 1-on-1 mock interview."
    elif any(k in low for k in ("send your resume", "share resume", "attach", "cv")):
        next_status = "Resume requested"
        intent = "Resume Requested"
        rec_action = "Attach your approved job-specific PDF resume and reply concisely confirming your availability."
    elif any(k in low for k in ("unfortunately", "not moving forward", "filled", "closed", "regret")):
        next_status = "Rejected"
        intent = "Closed / Rejected"
        rec_action = "Thank the recruiter gracefully for the update and ask to stay connected for future fresher/entry-level openings."
    else:
        next_status = "HR replied"
        intent = "Active Conversation"
        rec_action = "Send a clear, concise response answering their question while reiterating your core fit."

    drafted_reply = (
        f"Hi,\n\nThank you so much for getting back to me! "
        f"{'I would be glad to share my updated tailored resume right here.' if next_status == 'Resume requested' else ''}"
        f"{'I am excited to schedule our interview—please let me know which time slots work best for you.' if next_status == 'Interview invited' else ''}"
        f"{'Thank you for letting me know—I appreciate your time and would love to stay connected for future openings.' if next_status == 'Rejected' else ''}\n\nBest regards"
    ).strip()

    try:
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=f"Analyze this HR/recruiter reply and draft a natural, polite 50-90 word reply:\n\nHR Reply: {reply_text[:1500]}\nDetected Intent: {intent}\nReturn JSON: {{\"summary\": string, \"recommended_action\": string, \"suggested_reply\": string}}",
            system_instruction="Write helpful, sincere professional email replies.",
            temperature=0.3,
        )
        d = res.get("data") or {}
        if d.get("suggested_reply"):
            drafted_reply = d["suggested_reply"]
        if d.get("recommended_action"):
            rec_action = d["recommended_action"]
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        pass

    analysis = {
        "intent": intent,
        "recommended_status": next_status,
        "recommended_action": rec_action,
        "suggested_reply": drafted_reply,
        "analyzed_at": utc_now(),
    }
    updated = db.update_by_id(
        "outreach_messages",
        outreach_id,
        user_id,
        {"status": next_status, "updated_at": utc_now()},
    )
    return {"outreach": updated or out, "analysis": analysis}


async def generate_outreach_drafts(
    user_id: str,
    job: Dict[str, Any],
    contact: Dict[str, Any],
    resume: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    profile = db.select_one("profiles", id=user_id) or {}
    company_rec = db.select_one("companies", user_id=user_id, name=job.get("company", "")) or {}
    candidate_name = profile.get("full_name") or "Candidate"
    skills = ", ".join(((resume or {}).get("structured_data", {}).get("skills") or profile.get("skills") or [])[:6])
    projects = [p.get("name") for p in (profile.get("projects") or []) if isinstance(p, dict) and p.get("name")]
    strategy_info = recommend_job_outreach_strategy(job, [contact], resume)

    prompt = f"""Write natural, concise, warm, human-sounding outreach drafts tailored specifically to this job & strategy (NO generic templates or robotic AI buzzwords).

Recommended Strategy: {strategy_info['strategy_code']} — {strategy_info['strategy_name']}
Strategy Guidance: {strategy_info['why_selected']} | First Action: {strategy_info['first_action']}
Candidate: {candidate_name}
Top Verified Skills: {skills}
Key Projects: {', '.join(projects[:2])}
Target Job: {job.get('title')} at {job.get('company')}
Job Description Excerpt: {(job.get('description') or '')[:600]}
Company Overview: {(company_rec.get('overview') or '')[:350]}
Job URL: {job.get('application_url')}
Contact: {contact.get('name')} ({contact.get('designation')}, {contact.get('department')})
Tailored Resume Attachment: {resume.get('title') if resume else 'Standard resume'}

Return strict JSON:
{{
  "email_subject": "short specific subject line referencing role & strategy",
  "email_body": "concise 110-160 word cold email / referral request matching Strategy {strategy_info['strategy_code']} and specific JD alignment",
  "linkedin_connection_note": "under 280 characters polite connection note",
  "linkedin_referral_message": "concise 80-120 word LinkedIn DM after connecting",
  "follow_up_message": "polite 60-90 word Day 3-5 follow-up message"
}}
"""
    follow_up_dt = (datetime.now(timezone.utc) + timedelta(days=5)).strftime("%Y-%m-%d")

    try:
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="Write natural, polite, concise professional outreach in simple English.",
            temperature=0.4,
        )
        drafts = res["data"]
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        first_name = (contact.get("name") or "there").split()[0]
        drafts = {
            "email_subject": f"Referral Inquiry: {job.get('title')} at {job.get('company')} — {candidate_name}",
            "email_body": (
                f"Hi {first_name},\n\n"
                f"I hope your week is going well. My name is {candidate_name}, and I recently came across the "
                f"{job.get('title')} opening at {job.get('company')}.\n\n"
                f"With hands-on experience in {skills or 'software development'}"
                f"{f' and projects including {projects[0]}' if projects else ''}, I believe my background aligns closely with what your team is looking for.\n\n"
                f"If you are open to it, I would truly appreciate a referral or any quick advice on the role. "
                f"I have attached my tailored resume for your reference.\n\n"
                f"Thank you for your time!\n\nBest regards,\n{candidate_name}"
            ),
            "linkedin_connection_note": (
                f"Hi {first_name}, I'm {candidate_name}. I'm very interested in the {job.get('title')} role at {job.get('company')} "
                f"and would love to connect and learn from your experience on the team."
            )[:290],
            "linkedin_referral_message": (
                f"Hi {first_name}, thanks for connecting! I'm applying for the {job.get('title')} position at {job.get('company')} "
                f"({job.get('application_url')}). My background includes {skills or 'relevant engineering projects'}. "
                f"If you feel comfortable referring me, I'd be glad to share my resume. Appreciate your time!"
            ),
            "follow_up_message": (
                f"Hi {first_name}, just following up gently on my previous note regarding the {job.get('title')} role at "
                f"{job.get('company')}. Totally understand if you're busy — thank you again!"
            ),
        }

    existing = db.select_one(
        "outreach_messages",
        user_id=user_id,
        job_id=job["id"],
        contact_id=contact["id"],
    )
    payload = {
        "user_id": user_id,
        "job_id": job["id"],
        "contact_id": contact["id"],
        "resume_id": resume["id"] if resume else None,
        "email_subject": drafts.get("email_subject", ""),
        "email_body": drafts.get("email_body", ""),
        "linkedin_connection_note": drafts.get("linkedin_connection_note", ""),
        "linkedin_referral_message": drafts.get("linkedin_referral_message", ""),
        "follow_up_message": drafts.get("follow_up_message", ""),
        "status": existing.get("status", "Drafted") if existing and existing.get("status") == "Sent" else "Drafted",
        "follow_up_date": follow_up_dt,
        "updated_at": utc_now(),
    }
    if existing:
        record = db.update_by_id("outreach_messages", existing["id"], user_id, payload) or existing
    else:
        payload["created_at"] = utc_now()
        record = db.upsert("outreach_messages", payload)

    if job.get("application_status") in ("Discovered", "Shortlisted", "Resume Ready", "Contact Researched"):
        hist = list(job.get("status_history") or [])
        hist.append({
            "status": "Outreach Drafted",
            "changed_at": utc_now(),
            "strategy_code": strategy_info["strategy_code"],
            "strategy_name": strategy_info["strategy_name"],
            "note": f"Drafted outreach ({strategy_info['strategy_code']}) for {contact.get('name')}",
        })
        db.update_by_id("jobs", job["id"], user_id, {"application_status": "Outreach Drafted", "status_history": hist, "updated_at": utc_now()})

    record["strategy_info"] = strategy_info
    record["follow_up_schedule"] = build_followup_schedule()
    return record

