import json
import uuid
from typing import Any, Dict, List
from ..database import db, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError


def _fallback_prep_kit(job: Dict[str, Any], profile: Dict[str, Any], company_info: Dict[str, Any]) -> Dict[str, Any]:
    skills = profile.get("skills") or job.get("required_skills") or ["Python", "SQL", "OOP"]
    proj = (profile.get("projects") or [{}])[0]
    proj_name = proj.get("name") or "your key project"
    skills_str = ", ".join(skills[:5])

    return {
        "company_overview": company_info.get("overview") or f"{job.get('company')} is hiring for {job.get('title')}. Review their core products and engineering blog before the interview.",
        "role_explanation": f"The {job.get('title')} role focuses on {skills_str} and building reliable production systems.",
        "company_questions": [
            {"question": f"What do you know about {job.get('company')}'s core products and why do you want to work on this team?", "sample_answer": f"Mention {job.get('company')}'s focus areas, how your skills in {skills_str} fit the {job.get('title')} role, and your enthusiasm for shipping reliable systems."},
            {"question": f"Which engineering challenge in a {job.get('title')} role at {job.get('company')} excites you most?", "sample_answer": "Connect a concrete technical problem from the job description with how you approached a similar architecture in your own project."},
        ],
        "technical_questions": [
            {"question": f"How does {skills[0] if skills else 'your primary language'} handle memory management and concurrency?", "sample_answer": "Explain reference counting/GC or event loops/threads clearly with a real example from your work."},
            {"question": f"Explain REST API idempotency and how you design safe retries.", "sample_answer": "PUT/DELETE are naturally idempotent; for POST payments/mutations use idempotency keys stored server-side."},
        ],
        "programming_questions": [
            {"question": f"In {skills[0] if skills else 'Python'}, how do you optimize an O(n^2) nested lookup?", "sample_answer": "Use a hash map / dictionary or set to reduce lookup time from O(n) to O(1) average, yielding O(n) total."},
        ],
        "dsa_questions": [
            {"question": "Find two numbers in an array that add up to a target sum. What is the optimal time and space complexity?", "sample_answer": "Use a hash map storing value->index while iterating once: O(n) time and O(n) space."},
            {"question": "Detect a cycle in a linked list.", "sample_answer": "Use Floyd's slow and fast pointers: O(n) time and O(1) space."},
        ],
        "sql_dbms_questions": [
            {"question": "What is the difference between INNER JOIN and LEFT JOIN, and how do indexes speed up queries?", "sample_answer": "INNER JOIN keeps matching rows in both tables; LEFT JOIN preserves all left rows. B-Tree indexes avoid full table scans on WHERE/JOIN columns."},
            {"question": "Explain ACID properties in relational databases.", "sample_answer": "Atomicity, Consistency, Isolation, Durability ensure reliable transactions even under failures or concurrency."},
        ],
        "oop_questions": [
            {"question": "Explain encapsulation, inheritance, polymorphism, and abstraction with a practical example.", "sample_answer": "Use a payment processor interface (abstraction), different providers implementing pay() (polymorphism), private fields (encapsulation)."},
        ],
        "os_cn_questions": [
            {"question": "What is the difference between a process and a thread, and how do mutexes prevent race conditions?", "sample_answer": "Processes have isolated memory spaces while threads share heap/address space. A mutex enforces mutual exclusion on shared critical sections."},
            {"question": "Explain what happens from typing a URL in the browser until the HTTP response renders (DNS, TCP/TLS, HTTP).", "sample_answer": "DNS resolves domain to IP, TCP 3-way handshake + TLS handshake establish secure socket, browser sends HTTP request, server responds with HTML/JSON."},
        ],
        "project_questions": [
            {"question": f"Walk me through the architecture of {proj_name} and one tough bug you resolved.", "sample_answer": "Cover problem statement, data flow, tech choices, bottleneck/bug root cause, and measurable improvement."},
        ],
        "scenario_questions": [
            {"question": "An API endpoint suddenly spikes from 100ms to 4 seconds in production. How do you debug it?", "sample_answer": "Check metrics/logs, slow DB queries (EXPLAIN ANALYZE), connection pool exhaustion, external timeouts, and recent deploys."},
        ],
        "hr_questions": [
            {"question": "Tell me about yourself and why you want to join this team.", "sample_answer": f"Highlight your background in {skills_str}, key project {proj_name}, and genuine interest in {job.get('company')}'s mission."},
            {"question": "What are your strengths and one area you are actively improving?", "sample_answer": "Share a real engineering strength with proof and a concrete growth area with steps you're taking."},
        ],
        "behavioral_questions": [
            {"question": "Describe a time you disagreed with a teammate or received critical feedback (STAR format).", "sample_answer": "Use Situation, Task, Action, Result — focus on listening, data-driven discussion, and positive outcome."},
        ],
    }


async def generate_interview_prep_kit(user_id: str, job: Dict[str, Any]) -> Dict[str, Any]:
    profile = db.select_one("profiles", id=user_id) or {}
    company_info = db.select_one("companies", user_id=user_id, name=job.get("company", "")) or {}
    cust_resumes = [
        r for r in db.select_all("resumes", user_id=user_id, filters={"job_id": job["id"]})
        if not r.get("is_original")
    ]
    cust_data = cust_resumes[0].get("structured_data", {}) if cust_resumes else {}
    eff_skills = cust_data.get("skills") or profile.get("skills", [])
    eff_projects = cust_data.get("projects") or profile.get("projects", [])

    prompt = f"""Create a tailored, practical interview preparation kit for this candidate and job.
Reference the candidate's ACTUAL customized resume skills and projects, and include relevant Python/JavaScript/Java questions based on the job & resume.
Write sample answers in simple, clear, professional English.

Return strict JSON:
{{
  "company_overview": "...",
  "role_explanation": "...",
  "company_questions": [{{"question": "...", "sample_answer": "..."}}],
  "technical_questions": [{{"question": "...", "sample_answer": "..."}}],
  "programming_questions": [{{"question": "...", "sample_answer": "..."}}],
  "dsa_questions": [{{"question": "...", "sample_answer": "..."}}],
  "sql_dbms_questions": [{{"question": "...", "sample_answer": "..."}}],
  "oop_questions": [{{"question": "...", "sample_answer": "..."}}],
  "os_cn_questions": [{{"question": "...", "sample_answer": "..."}}],
  "project_questions": [{{"question": "...", "sample_answer": "..."}}],
  "scenario_questions": [{{"question": "...", "sample_answer": "..."}}],
  "hr_questions": [{{"question": "...", "sample_answer": "..."}}],
  "behavioral_questions": [{{"question": "...", "sample_answer": "..."}}]
}}

CANDIDATE CUSTOMIZED RESUME & PROFILE:
Skills: {eff_skills}
Projects: {json.dumps(eff_projects[:3])}
Experience: {json.dumps(profile.get('experience', [])[:3])}
Education: {json.dumps(profile.get('education', [])[:2])}

JOB:
Title: {job.get('title')}
Company: {job.get('company')}
Required Skills: {job.get('required_skills')}
Description: {(job.get('description') or '')[:2000]}

COMPANY OVERVIEW:
{company_info.get('overview', '')[:800]}
"""
    try:
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="You are a supportive senior engineering interviewer and career coach.",
            temperature=0.3,
        )
        prep_kit = res["data"]
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        prep_kit = _fallback_prep_kit(job, profile, company_info)

    session = db.upsert(
        "interview_sessions",
        {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "job_id": job["id"],
            "mode": "prep_kit",
            "prep_kit": prep_kit,
            "messages": [],
            "average_score": 0,
            "created_at": utc_now(),
            "updated_at": utc_now(),
        },
    )
    return session


async def start_mock_interview(user_id: str, job: Dict[str, Any], mode: str = "mock_technical") -> Dict[str, Any]:
    profile = db.select_one("profiles", id=user_id) or {}
    is_hr = mode == "mock_hr"
    focus = "HR & behavioral" if is_hr else "technical, coding, DSA, SQL/OOP, and project architecture"

    prompt = f"""You are conducting a {focus} mock interview for {job.get('title')} at {job.get('company')}.
Candidate skills: {profile.get('skills', [])}
Candidate projects: {json.dumps(profile.get('projects', [])[:2])}

Ask ONLY the FIRST opening interview question (one question at a time).
Return JSON: {{"question": "..."}}"""

    try:
        res = await llm_service.generate_json(user_id=user_id, prompt=prompt, temperature=0.4)
        first_q = res["data"].get("question")
    except Exception:
        first_q = None

    if not first_q:
        if is_hr:
            first_q = f"Tell me briefly about yourself and why you are excited about the {job.get('title')} role at {job.get('company')}."
        else:
            proj = (profile.get("projects") or [{}])[0].get("name") or "your most complex project"
            first_q = f"Let's start with your experience: walk me through the architecture of {proj} and the hardest technical trade-off you made."

    messages = [
        {
            "role": "interviewer",
            "question": first_q,
            "created_at": utc_now(),
        }
    ]
    return db.upsert(
        "interview_sessions",
        {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "job_id": job["id"],
            "mode": mode,
            "prep_kit": {},
            "messages": messages,
            "average_score": 0,
            "created_at": utc_now(),
            "updated_at": utc_now(),
        },
    )


async def evaluate_mock_answer(user_id: str, session_id: str, answer: str) -> Dict[str, Any]:
    session = db.select_one("interview_sessions", id=session_id, user_id=user_id)
    if not session:
        raise ValueError("Interview session not found.")

    job = db.select_one("jobs", id=session.get("job_id"), user_id=user_id) or {}
    profile = db.select_one("profiles", id=user_id) or {}
    messages: List[Dict[str, Any]] = list(session.get("messages") or [])

    last_q = ""
    for m in reversed(messages):
        if m.get("role") == "interviewer":
            last_q = m.get("question", "")
            break

    is_hr = session.get("mode") == "mock_hr"
    q_count = sum(1 for m in messages if m.get("role") == "interviewer")

    prompt = f"""Evaluate the candidate's mock interview answer and ask ONE follow-up or next question.

Role: {job.get('title')} at {job.get('company')}
Mode: {'HR / Behavioral' if is_hr else 'Technical Interview'}
Question asked: {last_q}
Candidate's answer: {answer}
Candidate skills: {profile.get('skills', [])}

Return strict JSON:
{{
  "score": 7,
  "feedback": "what was good",
  "mistakes": ["specific gap or mistake if any"],
  "suggested_answer": "concise stronger version in simple professional English",
  "next_question": "one next interview question"
}}"""

    try:
        res = await llm_service.generate_json(user_id=user_id, prompt=prompt, temperature=0.3)
        ev = res["data"]
    except Exception:
        words = len(answer.split())
        score = 8 if words >= 35 else (6 if words >= 15 else 4)
        ev = {
            "score": score,
            "feedback": "Clear attempt. Adding concrete examples, metrics, or edge cases will make your answer stronger.",
            "mistakes": [] if words >= 20 else ["Answer is too brief; interviewers look for structured reasoning (context, approach, trade-offs)."],
            "suggested_answer": "Structure your answer with: (1) direct core principle, (2) concrete example from your project, and (3) trade-offs or edge cases.",
            "next_question": (
                "Describe a challenging situation in a team and how you resolved it."
                if is_hr
                else f"Next technical question (#{q_count + 1}): How would you design and index a database table for high-read queries in a {job.get('title', 'backend')} system?"
            ),
        }

    score_val = max(1, min(10, int(ev.get("score", 6))))
    messages.append({
        "role": "candidate",
        "answer": answer,
        "score": score_val,
        "feedback": ev.get("feedback", ""),
        "mistakes": ev.get("mistakes") or [],
        "suggested_answer": ev.get("suggested_answer", ""),
        "created_at": utc_now(),
    })
    messages.append({
        "role": "interviewer",
        "question": ev.get("next_question", "Can you share one question you have for the team?"),
        "created_at": utc_now(),
    })

    scores = [m["score"] for m in messages if m.get("role") == "candidate" and isinstance(m.get("score"), (int, float))]
    avg = round(sum(scores) / len(scores), 1) if scores else 0.0

    updated = db.update_by_id(
        "interview_sessions",
        session_id,
        user_id,
        {"messages": messages, "average_score": avg, "updated_at": utc_now()},
    )
    return updated or session

