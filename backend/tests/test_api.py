import io
import uuid
import httpx
import pytest
from docx import Document
from docx.shared import Pt
from fastapi.testclient import TestClient

from app.main import app
from app.database import db, utc_now
from app.config import settings as app_settings

pytestmark = pytest.mark.live_e2e

client = TestClient(app)


def _create_sample_docx() -> bytes:
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)

    p = doc.add_paragraph("Aarav Sharma")
    p.runs[0].bold = True
    doc.add_paragraph("aarav.sharma@example.com | +91 9876543210 | Bangalore, India")
    doc.add_paragraph("PROFESSIONAL SUMMARY")
    doc.add_paragraph("Backend software engineer with experience in Python, FastAPI, SQL, and Docker.")
    doc.add_paragraph("TECHNICAL SKILLS")
    doc.add_paragraph("Python, FastAPI, PostgreSQL, SQL, Docker, Git, React")
    doc.add_paragraph("PROJECTS")
    doc.add_paragraph("Smart Inventory API")
    doc.add_paragraph("Built a REST API in FastAPI and PostgreSQL supporting 500 concurrent requests.")
    doc.add_paragraph("EDUCATION")
    doc.add_paragraph("B.Tech in Computer Science, NIT Karnataka (2020 - 2024)")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_full_backend_workflow():
    # 1. Health check
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    # 2. Register & Login (works against live Supabase Auth OR local JWT mode)
    email = f"cp_test_{uuid.uuid4().hex[:8]}@gmail.com"
    created_supabase_uid = None
    if app_settings.supabase_configured:
        assert r.json()["database_mode"] == "supabase"
        adm = httpx.post(
            f"{app_settings.SUPABASE_URL}/auth/v1/admin/users",
            headers={
                "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "email": email,
                "password": "Password123!",
                "email_confirm": True,
                "user_metadata": {"full_name": "Aarav Sharma"},
            },
            timeout=12.0,
        )
        assert adm.status_code in (200, 201), adm.text
        created_supabase_uid = adm.json()["id"]
    else:
        r = client.post("/api/auth/register", json={"email": email, "password": "Password123!", "full_name": "Aarav Sharma"})
        assert r.status_code == 200

    resume_id = None
    headers = {}
    try:
        r = client.post("/api/auth/login", json={"email": email, "password": "Password123!"})
        assert r.status_code == 200, r.text
        token = r.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        user_id = r.json()["user"]["id"]

        # 2.5 Initial guided workflow state (Step 1)
        r = client.get("/api/workflow", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["resume_status"] == "No resume uploaded"
        assert r.json()["current_step"]["id"] == "upload_resume"
        assert r.json()["progress_percent"] == 0

        # 3. Upload DOCX resume & verify storage metadata + replace flow
        docx_bytes = _create_sample_docx()
        r = client.post(
            "/api/resumes/upload",
            headers=headers,
            files={"file": ("Aarav_Resume.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["resume"]["storage_verified"] is True
        assert r.json()["resume"]["file_size"] == len(docx_bytes)
        profile = r.json()["profile"]
        assert "Python" in profile["skills"]
        assert "FastAPI" in profile["skills"]

        # Replace existing resume & confirm workflow advances to Step 2
        r = client.post(
            "/api/resumes/upload?replace=true",
            headers=headers,
            files={"file": ("Aarav_Resume_v2.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        assert r.status_code == 200, r.text
        resume_id = r.json()["resume"]["id"]
        assert r.json()["workflow"]["current_step"]["id"] == "job_preferences"
        assert r.json()["workflow"]["resume_status"] == "Uploaded"

        # 4. Save job preferences with optional preferred_industries
        r = client.put(
            "/api/preferences",
            headers=headers,
            json={
                "target_roles": ["Python Developer", "Backend Engineer"],
                "skills": ["Python", "FastAPI", "PostgreSQL"],
                "preferred_locations": ["Bangalore", "Remote"],
                "experience_level": "entry",
                "work_mode": "hybrid",
                "employment_type": "full-time",
                "preferred_industries": ["AI SaaS", "FinTech"],
            },
        )
        assert r.status_code == 200
        assert r.json()["preferences"]["preferred_industries"] == ["AI SaaS", "FinTech"]
        assert r.json()["workflow"]["current_step"]["id"] == "analyze_profile"

        # 4.5 Run Resume Analysis Agent
        r = client.post("/api/resumes/analyze", headers=headers)
        assert r.status_code == 200, r.text
        an = r.json()["analysis"]
        assert "Python" in an["skills_detected"]
        assert "relevant_job_roles" in an and len(an["relevant_job_roles"]) > 0
        assert "resume_improvement_suggestions" in an
        assert r.json()["workflow"]["resume_status"] == "Analysis completed"
        assert r.json()["workflow"]["current_step"]["id"] == "find_jobs"

        # 5. Insert a sample discovered job record to test matching, shortlist, customization, outreach, interview
        job_id = str(uuid.uuid4())
        db.upsert(
            "jobs",
            {
                "id": job_id,
                "user_id": user_id,
                "external_id": f"test-job-{job_id}",
                "title": "Python Backend Developer",
                "company": "Acme Cloud",
                "location": "Bangalore",
                "work_mode": "Hybrid",
                "employment_type": "Full-time",
                "salary": "12 LPA",
                "experience_required": "0-2 years",
                "posted_date": "2026-12-09",
                "source": "Test Verified",
                "application_url": "https://example.com/jobs/python-backend",
                "description": "Looking for Python, FastAPI, PostgreSQL, Docker, Kubernetes developer.",
                "required_skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "Kubernetes"],
                "application_status": "Discovered",
                "status_history": [{"status": "Discovered", "changed_at": utc_now(), "note": "Test"}],
                "discovered_at": utc_now(),
                "updated_at": utc_now(),
            },
        )

        # 6. Run Job Matcher
        r = client.post("/api/jobs/score", headers=headers)
        assert r.status_code == 200
        jobs = r.json()["jobs"]
        assert len(jobs) == 1
        assert jobs[0]["match_score"] > 50
        assert "Python" in jobs[0]["matching_skills"]
        assert "Kubernetes" in jobs[0]["missing_skills"]

        # 7. Shortlist via bulk select
        r = client.post("/api/jobs/bulk-select", headers=headers, json={"job_ids": [job_id], "selected": True})
        assert r.status_code == 200
        assert r.json()["updated"][0]["selected"] is True
        assert r.json()["updated"][0]["application_status"] == "Shortlisted"

        # 8. Customize Resume & verify PDF/DOCX downloads + zero fabricated skills
        r = client.post("/api/resumes/customize", headers=headers, json={"job_ids": [job_id], "resume_id": resume_id})
        assert r.status_code == 200
        cust = r.json()["resumes"][0]
        assert "Kubernetes" not in cust["structured_data"]["skills"]
        assert "Python" in cust["structured_data"]["skills"]

        r_pdf = client.get(f"/api/resumes/{cust['id']}/download?fmt=pdf", headers=headers)
        assert r_pdf.status_code == 200
        assert r_pdf.content.startswith(b"%PDF")

        r_docx = client.get(f"/api/resumes/{cust['id']}/download?fmt=docx", headers=headers)
        assert r_docx.status_code == 200
        assert r_docx.content.startswith(b"PK")

        # Approve customized resume
        r = client.post(f"/api/resumes/{cust['id']}/approve", headers=headers)
        assert r.status_code == 200
        assert r.json()["resume"]["status"] == "approved"

        # 9. Referral Contact approval + Outreach drafting + explicit confirmation guard
        contact_id = str(uuid.uuid4())
        db.upsert(
            "referral_contacts",
            {
                "id": contact_id,
                "user_id": user_id,
                "job_id": job_id,
                "name": "Priya Nair",
                "designation": "Senior Software Engineer",
                "company": "Acme Cloud",
                "department": "Engineering",
                "linkedin_url": "https://linkedin.com/in/priya-nair-example",
                "email": "",
                "email_verification_status": "not_found",
                "relevance_reason": "Backend team engineer",
                "source_url": "https://linkedin.com/in/priya-nair-example",
                "approval_status": "pending",
                "created_at": utc_now(),
            },
        )
        r = client.put(f"/api/contacts/{contact_id}/approval", headers=headers, json={"approval_status": "approved"})
        assert r.status_code == 200
        assert r.json()["contact"]["approval_status"] == "approved"

        r = client.post("/api/outreach/generate", headers=headers, json={"contact_ids": [contact_id]})
        assert r.status_code == 200
        outreach_id = r.json()["outreach"][0]["id"]

        # Send without confirm=true MUST fail
        r = client.post(f"/api/outreach/{outreach_id}/send", headers=headers)
        assert r.status_code == 400

        # 10. Interview Prep Kit (including OS/CN) + Mock Interview + Context-Aware Chat
        r = client.post("/api/interview/prep-kit", headers=headers, json={"job_id": job_id})
        assert r.status_code == 200
        assert "dsa_questions" in r.json()["session"]["prep_kit"]
        assert "os_cn_questions" in r.json()["session"]["prep_kit"]

        r = client.post(
            "/api/chat",
            headers=headers,
            json={
                "command": "Why did this job match?",
                "context": {
                    "current_stage": "interview_prep",
                    "current_route": "/interview",
                    "selected_job_id": job_id,
                },
            },
        )
        assert r.status_code == 200, r.text
        assert r.json().get("message", {}).get("content")

        r = client.post("/api/interview/mock/start", headers=headers, json={"job_id": job_id, "mode": "mock_technical"})
        assert r.status_code == 200
        session_id = r.json()["session"]["id"]

        r = client.post(
            "/api/interview/mock/answer",
            headers=headers,
            json={"session_id": session_id, "answer": "I used FastAPI with async SQLAlchemy and connection pooling, reducing p95 latency from 400ms to 85ms."},
        )
        assert r.status_code == 200
        assert r.json()["session"]["average_score"] >= 1

        # 11. Settings secret masking & disconnect
        r = client.put("/api/settings", headers=headers, json={"gemini_api_key": "AIzaSyTestSecretKey123456"})
        assert r.status_code == 200
        assert r.json()["gemini"]["connected"] is True
        assert "AIzaSyTestSecretKey123456" not in str(r.json())
        assert r.json()["gemini"]["masked_key"] == "AIza...3456"

        r = client.post("/api/settings/disconnect", headers=headers, json={"provider": "gemini"})
        assert r.status_code == 200
        assert r.json()["gemini"]["connected"] is False

        # 12. Contact email update & Application confirmation
        r = client.put(f"/api/contacts/{contact_id}/email", headers=headers, json={"email": "priya@acmecloud.example"})
        assert r.status_code == 200
        assert r.json()["contact"]["email_verification_status"] == "user_provided"

        r = client.put(f"/api/jobs/{job_id}/status", headers=headers, json={"application_status": "Applied", "notes": "Submitted on portal"})
        assert r.status_code == 200
        assert r.json()["job"]["application_status"] == "Applied"

        # 13. Re-login persistence verification
        r = client.post("/api/auth/login", json={"email": email, "password": "Password123!"})
        assert r.status_code == 200
        hdr2 = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = client.get("/api/jobs", headers=hdr2)
        assert r.status_code == 200
        persisted_job = next((j for j in r.json()["jobs"] if j["id"] == job_id), None)
        assert persisted_job is not None and persisted_job["application_status"] == "Applied"

        r_wf = client.get("/api/workflow", headers=hdr2)
        assert r_wf.status_code == 200
        assert r_wf.json()["completed_count"] >= 9
        assert r_wf.json()["latest_resume"]["storage_verified"] is True

        # 13.5 Application Ready package (cover letter & form data), Conversations Isolation, Monitor CRUD, Notification Prefs, Job Alert Email Ingestion
        r_ready = client.get("/api/applications/ready", headers=hdr2)
        assert r_ready.status_code == 200, r_ready.text
        pkgs = r_ready.json()["applications"]
        assert len(pkgs) >= 1
        assert "form_data" in pkgs[0]
        assert pkgs[0]["form_data"].get("official_application_url") == "https://example.com/jobs/python-backend"

        # Two isolated conversations
        r_c1 = client.post("/api/conversations", headers=hdr2, json={"title": "Chat 1 Python"})
        assert r_c1.status_code == 200
        c1_id = r_c1.json()["conversation"]["id"]

        r_c2 = client.post("/api/conversations", headers=hdr2, json={"title": "Chat 2 AI/ML"})
        assert r_c2.status_code == 200
        c2_id = r_c2.json()["conversation"]["id"]

        # Non-job personal email MUST be ignored by job alert agent
        r_pers = client.post(
            "/api/alerts/parse-email",
            headers=hdr2,
            json={
                "sender": "friend@gmail.com",
                "subject": "Dinner tonight at 8pm?",
                "text_body": "Hey, let us catch up later.",
                "conversation_id": c1_id,
            },
        )
        assert r_pers.status_code == 200
        assert r_pers.json()["accepted"] is False

        # Valid LinkedIn job alert email -> ingested into Chat 1 ONLY + notification dispatched + duplicate skipped
        alert_html = """
        <html><body>
          <div><a href="https://www.linkedin.com/jobs/view/99887766/?utm_source=email">Junior Python Developer</a> | CloudStack India | Bangalore | Rs 8 LPA | 0-1 years | Python FastAPI SQL</div>
        </body></html>
        """
        r_alert = client.post(
            "/api/alerts/parse-email",
            headers=hdr2,
            json={
                "sender": "jobalerts-noreply@linkedin.com",
                "subject": "New Job Alert: Junior Python Developer in Bangalore",
                "html_body": alert_html,
                "conversation_id": c1_id,
            },
        )
        assert r_alert.status_code == 200, r_alert.text
        assert r_alert.json()["accepted"] is True
        assert r_alert.json()["discovered_count"] == 1

        # Re-ingesting same job URL -> deduplicated (0 new)
        r_alert_dup = client.post(
            "/api/alerts/parse-email",
            headers=hdr2,
            json={
                "sender": "jobalerts-noreply@linkedin.com",
                "subject": "New Job Alert: Junior Python Developer in Bangalore",
                "html_body": alert_html,
                "conversation_id": c1_id,
            },
        )
        assert r_alert_dup.status_code == 200
        assert r_alert_dup.json()["discovered_count"] == 0
        assert r_alert_dup.json()["duplicate_count"] >= 1

        # Verify Chat 1 has the ingested job while Chat 2 remains empty & isolated
        snap1 = client.get(f"/api/conversations/{c1_id}", headers=hdr2).json()
        snap2 = client.get(f"/api/conversations/{c2_id}", headers=hdr2).json()
        assert len(snap1["jobs"]) == 1
        assert snap1["jobs"][0]["source"] == "LinkedIn Job Alert"
        assert len(snap2["jobs"]) == 0

        # Monitor profile CRUD + Notification prefs
        r_np = client.put(
            "/api/notifications/preferences",
            headers=hdr2,
            json={"notify_mode": "all", "high_match_threshold": 65, "telegram_bot_token": "123456:TEST_TOKEN", "telegram_chat_id": "9999"},
        )
        assert r_np.status_code == 200
        assert r_np.json()["preferences"]["notify_mode"] == "all"
        assert "123456:TEST_TOKEN" not in str(r_np.json())

        r_mon = client.post(
            "/api/monitors",
            headers=hdr2,
            json={
                "name": "Python Daily Monitor",
                "conversation_id": c1_id,
                "role": "Python Developer",
                "location": "India",
                "interval_minutes": 30,
                "enabled": True,
            },
        )
        assert r_mon.status_code == 200
        mon_id = r_mon.json()["monitor"]["id"]
        assert client.get("/api/monitors", headers=hdr2).json()["monitors"][0]["id"] == mon_id
        assert client.delete(f"/api/monitors/{mon_id}", headers=hdr2).status_code == 200

        # Integration statuses endpoint
        r_src = client.get("/api/integrations/sources", headers=hdr2)
        assert r_src.status_code == 200
        assert any(s["source"] == "Gmail Job Alert Email Agent" for s in r_src.json()["sources"])

        # 13.7 V2/V3/Quality Upgrades: India Filter, Structured JD, Strict Matcher, Eligibility, Route Classifier
        from app.agents.job_hunter import (
            analyze_experience_eligibility,
            classify_application_route_url,
            classify_freshness,
            classify_india_eligibility,
            extract_structured_jd,
        )
        from app.agents.job_matcher import deterministic_match
        assert classify_freshness("Today")[0] == "Posted within the last 24 hours"
        assert classify_freshness("")[0] == "Posting date unavailable"
        assert classify_india_eligibility("Bengaluru, India")["is_india_job"] is True
        assert classify_india_eligibility("Remote - Worldwide")["is_remote_open_to_india"] is True
        assert classify_india_eligibility("Indianapolis, IN, USA")["is_international_only"] is True
        sjd = extract_structured_jd(
            "About us: We build APIs.\nResponsibilities:\n- Build FastAPI services\nRequirements:\n- Python, SQL, 0-1 years\nPreferred:\n- Docker",
            title="Python Developer",
            company="TechCorp India",
            location="Bangalore, India",
            application_url="https://example.com/jobs/1",
        )
        assert sjd["full_jd_available"] is True and len(sjd["responsibilities"]) >= 1
        sjd_short = extract_structured_jd("Python Developer at X.", title="Python Developer", company="X")
        assert sjd_short["full_jd_available"] is False and "Full job description unavailable" in sjd_short["jd_notice"]
        # US-only or sales mismatch capped cleanly below 35%
        m_us = deterministic_match(
            {"title": "Territory Account Executive", "company": "USCo", "location": "Indianapolis, IN, USA", "required_skills": ["Enterprise Sales", "CRM"], "description": "5+ years B2B sales in Ohio Valley"},
            {"skills": ["Python", "FastAPI", "SQL"], "projects": [{"name": "API"}], "education": [{"degree": "MCA"}]},
            {"target_roles": ["Python Developer"], "preferred_locations": ["India"], "experience_level": "fresher"},
        )
        assert m_us["match_score"] <= 35 and m_us["match_breakdown"]["location_mismatch_failed"] is True
        assert "skills_match" in m_us["match_breakdown"] and "education_eligibility" in m_us["match_breakdown"]
        el_ok = analyze_experience_eligibility("Junior Python Developer", "1 year preferred. Freshers can apply with strong SQL.", "0-1 years")
        assert el_ok["freshers_eligible"] is True
        assert el_ok["eligibility_code"] in ("ZERO_EXPERIENCE", "FRESHER_ELIGIBLE", "EXPERIENCE_PREFERRED", "UP_TO_1_YEAR")
        el_hard = analyze_experience_eligibility("Senior Backend Architect", "Minimum 5+ years mandatory Python production leadership.", "5+ years")
        assert el_hard["freshers_eligible"] is False and el_hard["eligibility_code"] == "EXPERIENCE_MANDATORY"

        rt_ats = classify_application_route_url("https://boards.greenhouse.io/acme/jobs/12345", "Greenhouse")
        assert rt_ats["route_type"] == "ATS application page" and rt_ats["verified"] is True
        rt_home = classify_application_route_url("https://example.com/careers", "Web")
        assert rt_home["route_type"] == "Application route unavailable" and rt_home["verified"] is False

        # Realistic LinkedIn Connectivity 9-field check + Saved Search URLs
        r_li = client.get("/api/integrations/linkedin", headers=hdr2)
        assert r_li.status_code == 200
        li_d = r_li.json()["linkedin"]
        assert li_d["linkedin_account_authenticated"] is False
        for li_k in (
            "account_connected",
            "authentication_status",
            "profile_access",
            "job_discovery_access",
            "public_post_discovery_access",
            "feed_access_permission",
            "last_successful_sync",
            "permission_restrictions",
            "connection_errors",
        ):
            assert li_k in li_d
        assert client.put("/api/linkedin/saved-searches", headers=hdr2, json={"urls": ["not-a-url"]}).status_code == 400
        r_saved_u = client.put("/api/linkedin/saved-searches", headers=hdr2, json={"urls": ["https://remotive.com/remote-jobs/feed"]})
        assert r_saved_u.status_code == 200 and "https://remotive.com/remote-jobs/feed" in r_saved_u.json()["linkedin"]["saved_search_urls"]

        # Scoring weights CRUD & Batch Analyze
        r_w = client.put("/api/jobs/scoring-weights", headers=hdr2, json={"skills": 30, "eligibility": 25, "freshness": 20, "role": 15, "location": 10})
        assert r_w.status_code == 200 and r_w.json()["weights"]["freshness"] == 20
        r_ba = client.post("/api/jobs/batch-analyze", headers=hdr2, json={"conversation_id": c1_id})
        assert r_ba.status_code == 200 and "batch_summary" in r_ba.json()

        # Strategy Engine & Role Readiness & HR Reply Analyzer
        r_strat = client.get(f"/api/jobs/{job_id}/strategy", headers=hdr2)
        assert r_strat.status_code == 200 and r_strat.json()["strategy"]["strategy_code"].startswith("Strategy")
        r_rr = client.get("/api/profiles/role-readiness", headers=hdr2)
        assert r_rr.status_code == 200 and any(rr["role"] == "Python Developer" for rr in r_rr.json()["roles"])
        r_rep = client.post(f"/api/outreach/{outreach_id}/analyze-reply", headers=hdr2, json={"reply_text": "Thanks! We would like to schedule a technical interview round next week."})
        assert r_rep.status_code == 200 and r_rep.json()["analysis"]["recommended_status"] == "Interview invited"

        # HR Radar post analysis: exact networking collaboration example + 5 message types + Priority 6 strategy rules
        r_hr = client.post(
            "/api/hr-radar/analyze",
            headers=hdr2,
            json={
                "author_name": "Neha Verma",
                "designation": "Technical Recruiter",
                "company": "InsightGrid",
                "raw_text": (
                    "Looking to connect with skilled Business Analysts, Data Analysts & Operations Analysts! "
                    "Especially those experienced in Power BI, SQL, Excel, Reporting & Business Intelligence. "
                    "Exploring future projects and potential collaborations. Drop your expertise, experience & country below. Let's connect!"
                ),
                "conversation_id": c1_id,
            },
        )
        assert r_hr.status_code == 200, r_hr.text
        hr_post = r_hr.json()["post"]
        assert hr_post["category"] in ("FUTURE_COLLABORATION", "RECRUITER_NETWORKING", "TALENT_POOL")
        assert hr_post["category"] != "CONFIRMED_OPENING"
        assert hr_post["approval_status"] in ("NEEDS_REVIEW", "RECOMMENDED", "SKIPPED")
        assert hr_post["approval_status"] != "APPROVED"  # never auto-approved
        assert hr_post["email_status"] == "Unavailable"
        assert hr_post["recommended_strategy"] != "Email First"
        for msg_k in ("connection_note", "dm_draft", "cold_email", "referral_request", "follow_up_message"):
            assert hr_post.get(msg_k)
        assert "Power BI" not in hr_post["matching_skills"]
        assert client.put(f"/api/hr-radar/{hr_post['id']}/approval", headers=hdr2, json={"approval_status": "APPROVED"}).json()["post"]["approval_status"] == "APPROVED"

        # Conversation snapshot includes linkedin_monitoring_summary
        c_snap = client.get(f"/api/conversations/{c1_id}", headers=hdr2)
        assert c_snap.status_code == 200 and "linkedin_monitoring_summary" in c_snap.json()

        # Low-match / irrelevant post MUST default to SKIPPED and refuse APPROVED override when IRRELEVANT
        r_low = client.post(
            "/api/hr-radar/analyze",
            headers=hdr2,
            json={"author_name": "Random", "raw_text": "Happy Monday everyone, enjoying a great cup of coffee today!", "conversation_id": c1_id},
        ).json()["post"]
        assert r_low["category"] == "IRRELEVANT" and r_low["approval_status"] == "SKIPPED"
        assert client.put(f"/api/hr-radar/{r_low['id']}/approval", headers=hdr2, json={"approval_status": "APPROVED"}).json()["post"]["approval_status"] == "NEEDS_REVIEW"

        client.delete(f"/api/conversations/{c1_id}", headers=hdr2)
        client.delete(f"/api/conversations/{c2_id}", headers=hdr2)

        # 14. Delete customized & original resumes (DB + Storage cleanup)
        r = client.delete(f"/api/resumes/{cust['id']}", headers=hdr2)
        assert r.status_code == 200
        assert r.json()["deleted"] is True

        r = client.delete(f"/api/resumes/{resume_id}", headers=hdr2)
        assert r.status_code == 200
        assert r.json()["deleted"] is True

        # 15. Verify production fail-closed guard (no silent SQLite in production)
        prev_env = app_settings.APP_ENV
        try:
            app_settings.APP_ENV = "production"
            if not app_settings.supabase_configured:
                with pytest.raises(RuntimeError):
                    db._ensure_mode()
        finally:
            app_settings.APP_ENV = prev_env
    finally:
        if created_supabase_uid:
            httpx.delete(
                f"{app_settings.SUPABASE_URL}/auth/v1/admin/users/{created_supabase_uid}",
                headers={
                    "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                },
                timeout=10.0,
            )


def test_cron_endpoint_security_and_primary_frontend_url():
    from app.config import settings as app_settings

    # Comma-separated FRONTEND_URL must allow multiple CORS origins while OAuth redirects use primary origin only
    prev_f = app_settings.FRONTEND_URL
    prev_cron = app_settings.CRON_SECRET
    prev_env = app_settings.APP_ENV
    prev_jwt = app_settings.JWT_SECRET
    try:
        app_settings.FRONTEND_URL = "https://careerpilot.vercel.app,http://localhost:3000"
        assert app_settings.primary_frontend_url == "https://careerpilot.vercel.app"
        assert "http://localhost:3000" in app_settings.cors_origins

        # Production fail-closed checks: no silent dev JWT default or localhost CORS
        app_settings.APP_ENV = "production"
        app_settings.JWT_SECRET = "careerpilot-dev-secret-change-in-production"
        with pytest.raises(RuntimeError):
            app_settings.assert_production_ready()
        app_settings.FRONTEND_URL = ""
        assert app_settings.cors_origins == []

        # Cron endpoint fails closed when secret unset or mismatched
        app_settings.CRON_SECRET = "test-cron-secret-123"
        r_bad = client.post("/api/cron/run-monitors", headers={"X-Cron-Secret": "wrong"})
        assert r_bad.status_code == 403

        r_ok = client.post("/api/cron/run-monitors", headers={"X-Cron-Secret": "test-cron-secret-123"})
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "ok"
    finally:
        app_settings.APP_ENV = prev_env
        app_settings.JWT_SECRET = prev_jwt
        app_settings.FRONTEND_URL = prev_f
        app_settings.CRON_SECRET = prev_cron



def test_india_first_filtering_and_two_stage_matcher():
    from app.agents.job_hunter import (
        _internshala_slug,
        analyze_experience_eligibility,
        check_role_eligibility,
        classify_india_eligibility,
    )
    from app.agents.job_matcher import deterministic_match
    from app.services.resume_parser import heuristic_parse_resume

    # 1. Country / India eligibility hard gates (never treat US-Remote / Homeoffice as India)
    assert classify_india_eligibility("US-Remote", "Software Engineer", "Work in US", "Greenhouse")["is_international_only"] is True
    assert classify_india_eligibility("Remote in US", "Python Developer", "United States only", "Remotive")["is_international_only"] is True
    assert classify_india_eligibility("Homeoffice", "Backend Developer", "Berlin team", "Arbeitnow")["is_international_only"] is True
    assert classify_india_eligibility("Delhi, MI", "Web Experience Intern", "Michigan", "LinkedIn")["is_international_only"] is True
    assert classify_india_eligibility("Remote", "Software Engineer", "Must reside in EST timezone", "Lever")["is_international_only"] is True
    bengaluru = classify_india_eligibility("Bengaluru, Karnataka, India", "Python Developer", "Onsite in Bengaluru", "Naukri")
    assert bengaluru["is_india_job"] is True and bengaluru["india_priority_rank"] == 0
    remote_india = classify_india_eligibility("Remote - India", "Backend Developer", "Open to candidates across India", "LinkedIn")
    assert (remote_india["is_india_job"] or remote_india["is_remote_open_to_india"]) and remote_india["is_international_only"] is False
    global_remote = classify_india_eligibility("Worldwide", "Backend Developer", "Open to candidates across India", "Remotive")
    assert global_remote["is_remote_open_to_india"] is True and global_remote["is_international_only"] is False

    # 2. Senior executive & unrelated role checks + clean Internshala slug
    assert analyze_experience_eligibility("Chief Operating Officer", "Executive leadership", "")["eligibility_code"] in ("NOT_ELIGIBLE", "EXPERIENCE_MANDATORY")
    assert analyze_experience_eligibility("Fullstack Senior Software Engineer", "Build backend services", "")["eligibility_code"] in ("NOT_ELIGIBLE", "EXPERIENCE_MANDATORY")
    assert analyze_experience_eligibility("Senior Solutions Architect", "As an Equal Opportunity Employer for internal and international teams, work with Python.", "")["eligibility_code"] == "EXPERIENCE_MANDATORY"
    assert check_role_eligibility("Business Operations Associate", "Client coordination", ["Python Developer", "Backend Developer"])[0] is False
    assert check_role_eligibility("Finance Systems Functional SME", "ERP billing", ["Python Developer", "Backend Developer"])[0] is False
    assert check_role_eligibility("Dot Net Developer", "ASP.NET MVC", ["Python Developer", "Full Stack Developer"])[0] is False
    assert check_role_eligibility("Python Developer Intern", "Build FastAPI backend", ["Python Developer", "Backend Developer"])[0] is True
    assert _internshala_slug("Python Developer Java Python") == "python"

    # 3. Two-Stage matching prevents Business Operations (Git-only) & US-Remote from high scores
    sample_profile = {
        "skills": ["Python", "JavaScript", "Java", "C++", "React", "Node.js", "Express", "PyTorch", "SQL", "PostgreSQL", "MongoDB", "Git", "REST API"],
        "projects": [
            {"name": "DermaVision AI - Skin Lesion Classification", "description": "PyTorch EfficientNet CNN classification", "tech_stack": ["Python", "PyTorch"], "bullets": ["Trained classification model"]},
            {"name": "ClassGPT - AI-Powered Study Assistant", "description": "RAG study assistant using React, Node.js, Python, REST API", "tech_stack": ["Python", "React", "Node.js", "REST API"], "bullets": ["Built API backend"]},
        ],
        "education": [{"degree": "Master of Computer Applications (MCA)", "institution": "Manipal University Jaipur"}],
        "experience": [],
        "internship_experience": [],
    }
    prefs = {
        "target_roles": ["Python Developer", "Backend Developer", "Software Developer", "AI/ML Engineer"],
        "preferred_locations": ["India", "Bengaluru", "Noida", "Gurugram", "Delhi NCR"],
        "experience_level": "fresher",
        "work_mode": "any",
    }

    biz_ops = deterministic_match(
        {
            "title": "Business Operations Associate",
            "company": "OpsCorp",
            "location": "Bengaluru, India",
            "description": "Manage operations and coordinate workflows. Git familiarity helpful.",
            "required_skills": ["Git", "Excel", "Operations"],
            "experience_required": "Fresher",
            "source": "LinkedIn",
        },
        sample_profile,
        prefs,
    )
    assert biz_ops["match_score"] <= 28
    assert biz_ops["match_breakdown"]["role_mismatch_failed"] is True
    assert biz_ops["match_breakdown"]["stage_a_passed"] is False

    us_stripe = deterministic_match(
        {
            "title": "Backend Software Engineer",
            "company": "Stripe",
            "location": "US-Remote",
            "description": "Build distributed Python and SQL systems across the US.",
            "required_skills": ["Python", "SQL", "REST API"],
            "experience_required": "0-1 years",
            "source": "Greenhouse",
        },
        sample_profile,
        prefs,
    )
    assert us_stripe["match_score"] <= 25
    assert us_stripe["match_breakdown"]["location_mismatch_failed"] is True

    good_india_py = deterministic_match(
        {
            "title": "Python Developer (Fresher)",
            "company": "Bengaluru Tech",
            "location": "Bengaluru, Karnataka, India",
            "description": "Looking for fresher MCA/B.Tech developers skilled in Python, SQL, REST API, and PyTorch.",
            "required_skills": ["Python", "SQL", "REST API"],
            "experience_required": "Fresher / 0-1 years",
            "source": "Internshala",
        },
        sample_profile,
        prefs,
    )
    assert good_india_py["match_breakdown"]["stage_a_passed"] is True
    assert good_india_py["match_score"] >= 70
    assert any("Python" in w for w in good_india_py["match_breakdown"]["why_matches"])

    # 4. Resume parser must not treat two-column certificate lines as projects
    two_col_txt = """Deepanshu Kumar
MCA | Manipal University Jaipur
TECHNICAL SKILLS
Python, JavaScript, SQL, React, PyTorch, Git
PROJECTS
DermaVision AI – Skin Lesion Classification
• Built medical image classification model using Python and PyTorch.
ClassGPT – AI-Powered Study Assistant
• Built study assistant using React, Node.js, and REST API.
Machine Learning & Artificial Intelligence
Generative AI & Prompt Engineering
Agentic AI
GitHub
EDUCATION
Master of Computer Applications (MCA)
Manipal University Jaipur
"""
    parsed = heuristic_parse_resume(two_col_txt)
    proj_names = [p["name"] for p in parsed["projects"]]
    assert any("DermaVision AI" in n for n in proj_names)
    assert any("ClassGPT" in n for n in proj_names)
    assert not any("Agentic AI" == n or "GitHub" == n or "Prompt Engineering" in n for n in proj_names)
    assert any("Agentic AI" in c or "Prompt Engineering" in c for c in parsed["certifications"])


def test_jobs_upsert_preserves_id_with_fk_children():
    import httpx
    from app.config import settings as app_settings
    from app.database import db

    email = f"cp_fk_{uuid.uuid4().hex[:8]}@gmail.com"
    created_supabase_uid = None
    if app_settings.supabase_configured:
        adm = httpx.post(
            f"{app_settings.SUPABASE_URL}/auth/v1/admin/users",
            headers={
                "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                "Content-Type": "application/json",
            },
            json={"email": email, "password": "Password123!", "email_confirm": True},
            timeout=12.0,
        )
        assert adm.status_code in (200, 201), adm.text
        uid = adm.json()["id"]
        created_supabase_uid = uid
    else:
        uid = str(uuid.uuid4())
        db.upsert("profiles", {"id": uid, "email": email, "full_name": "FK Tester"})

    try:
        j1 = db.upsert(
            "jobs",
            {
                "user_id": uid,
                "external_id": "fk_ext_1",
                "title": "Python Developer",
                "company": "Acme India",
                "source": "LinkedIn",
                "application_url": "https://example.com/jobs/1",
                "description": "Python and SQL role.",
            },
            conflict_cols=["user_id", "external_id"],
        )
        orig_job_id = j1["id"]

        # Attach child FK row referencing jobs(id) (previously triggered 409 Conflict on re-upsert)
        db.upsert(
            "outreach_messages",
            {
                "id": str(uuid.uuid4()),
                "user_id": uid,
                "job_id": orig_job_id,
                "email_subject": "Referral request",
            },
        )

        # Re-upsert same (user_id, external_id) with and without a stale id: must succeed & preserve orig_job_id
        j2 = db.upsert(
            "jobs",
            {
                "id": str(uuid.uuid4()),
                "user_id": uid,
                "external_id": "fk_ext_1",
                "title": "Python Developer (Updated)",
                "company": "Acme India",
                "source": "LinkedIn",
                "application_url": "https://example.com/jobs/1",
                "description": "Updated description.",
            },
            conflict_cols=["user_id", "external_id"],
        )
        assert j2["id"] == orig_job_id
        assert j2["title"] == "Python Developer (Updated)"
    finally:
        if created_supabase_uid:
            httpx.delete(
                f"{app_settings.SUPABASE_URL}/auth/v1/admin/users/{created_supabase_uid}",
                headers={
                    "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                },
                timeout=10.0,
            )


def test_auth_resend_cooldown_refresh_and_verify(monkeypatch):
    import httpx
    from app.config import settings as app_settings
    from app.services import auth_service

    auth_service._EMAIL_SEND_TIMESTAMPS.clear()
    auth_service._SIGNUP_DEDUP_TIMESTAMPS.clear()
    calls = []

    class _FakeResp:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body
            self.content = b"1"
            self.headers = {}

        def json(self):
            return self._body

    # 1. Mock GoTrue responses to verify redirect_to, error classification, dedup/cooldown, and 503 vs 401 behavior
    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if "/auth/v1/signup" in url:
                em = kwargs["json"]["email"]
                if "ratelimit" in em:
                    return _FakeResp(429, {"error_code": "over_email_send_rate_limit", "msg": "email rate limit exceeded"})
                if "smtperr" in em:
                    return _FakeResp(500, {"msg": "Error sending confirmation email"})
                return _FakeResp(
                    200,
                    {
                        "user": {"id": str(uuid.uuid4()), "email": em, "identities": [{"id": "id1"}]},
                        "access_token": None,
                    },
                )
            if "/auth/v1/resend" in url:
                em = kwargs["json"]["email"]
                if "ratelimit2" in em:
                    return _FakeResp(429, {"msg": "For security purposes, you can only request this after 45 seconds."})
                return _FakeResp(200, {})
            if "/auth/v1/token?grant_type=password" in url:
                return _FakeResp(400, {"error_code": "email_not_confirmed", "error_description": "Email not confirmed"})
            if "/auth/v1/verify" in url:
                return _FakeResp(
                    200,
                    {
                        "access_token": "tok_verified_123",
                        "refresh_token": "rt_verified_123",
                        "expires_in": 3600,
                        "user": {"id": str(uuid.uuid4()), "email": "verified@example.com", "user_metadata": {"full_name": "Verified User"}},
                    },
                )
            return _FakeResp(400, {"msg": "unexpected"})

        async def get(self, url, **kwargs):
            if "/auth/v1/user" in url:
                raise httpx.ReadTimeout("Transient timeout")
            return _FakeResp(404, {})

    monkeypatch.setattr(auth_service.httpx, "AsyncClient", _FakeAsyncClient)
    prev_url, prev_anon, prev_srv = app_settings.SUPABASE_URL, app_settings.SUPABASE_ANON_KEY, app_settings.SUPABASE_SERVICE_ROLE_KEY
    prev_front = app_settings.FRONTEND_URL
    try:
        app_settings.SUPABASE_URL = "https://mock.supabase.co"
        app_settings.SUPABASE_ANON_KEY = "mock-anon-key"
        app_settings.SUPABASE_SERVICE_ROLE_KEY = "mock-srv-key"
        app_settings.FRONTEND_URL = "https://careerpilot-ai-mu-pied.vercel.app"

        # Fresh signup sends cleanly once with clean message & no unnecessary initial countdown
        r_reg = client.post("/api/auth/register", json={"email": "newuser@example.com", "password": "Password123!", "full_name": "New User"})
        assert r_reg.status_code == 200, r_reg.text
        assert r_reg.json()["requires_email_confirmation"] is True
        assert r_reg.json()["cooldown_seconds"] == 0
        assert r_reg.json()["message"] == "Verification email sent. Please check your inbox."
        assert calls[0][1]["params"]["redirect_to"] == "https://careerpilot-ai-mu-pied.vercel.app/auth/callback"

        # Rapid duplicate signup click for same email is deduped server-side without calling GoTrue twice
        calls_before = len(calls)
        r_dup = client.post("/api/auth/register", json={"email": "newuser@example.com", "password": "Password123!", "full_name": "New User"})
        assert r_dup.status_code == 429
        assert r_dup.json()["code"] == "cooldown_active"
        assert len(calls) == calls_before

        # First manual resend succeeds cleanly and activates 60s safety cooldown; second immediate resend hits cooldown
        r_res1 = client.post("/api/auth/resend", json={"email": "newuser@example.com"})
        assert r_res1.status_code == 200
        assert r_res1.json()["cooldown_seconds"] == 60
        calls_before2 = len(calls)
        r_res2 = client.post("/api/auth/resend", json={"email": "newuser@example.com"})
        assert r_res2.status_code == 429
        assert r_res2.json()["code"] == "cooldown_active"
        assert r_res2.json()["retry_after_seconds"] > 0
        assert len(calls) == calls_before2

        # Project email rate limit returns 429 email_rate_limit_exceeded with retry_after_seconds == 0 (no fake 60s timer)
        r_rl = client.post("/api/auth/register", json={"email": "ratelimit@example.com", "password": "Password123!"})
        assert r_rl.status_code == 429
        assert r_rl.json()["code"] == "email_rate_limit_exceeded"
        assert r_rl.json()["retry_after_seconds"] == 0

        # SMTP configuration / mail delivery failure maps to 503 email_delivery_failed (NOT rate limit)
        r_smtp = client.post("/api/auth/register", json={"email": "smtperr@example.com", "password": "Password123!"})
        assert r_smtp.status_code == 503
        assert r_smtp.json()["code"] == "email_delivery_failed"

        # Per-user burst cooldown ("only request this after 45 seconds") extracts exact retry wait
        r_rl2 = client.post("/api/auth/resend", json={"email": "ratelimit2@example.com"})
        assert r_rl2.status_code == 429
        assert r_rl2.json()["code"] == "resend_cooldown"
        assert r_rl2.json()["retry_after_seconds"] == 45

        # Unconfirmed login returns 403 email_not_confirmed
        r_unconf = client.post("/api/auth/login", json={"email": "newuser@example.com", "password": "Password123!"})
        assert r_unconf.status_code == 403
        assert r_unconf.json()["code"] == "email_not_confirmed"

        # Callback token_hash verification
        r_ver = client.post("/api/auth/verify", json={"token_hash": "hash_abc", "type": "signup"})
        assert r_ver.status_code == 200
        assert r_ver.json()["verified"] is True
        assert r_ver.json()["access_token"] == "tok_verified_123"
        assert r_ver.json()["refresh_token"] == "rt_verified_123"

        # Transient Supabase timeout in verify_token returns 503 (NOT 401 logout!)
        r_503 = client.get("/api/auth/me", headers={"Authorization": "Bearer not-a-local-jwt"})
        assert r_503.status_code == 503
    finally:
        app_settings.SUPABASE_URL = prev_url
        app_settings.SUPABASE_ANON_KEY = prev_anon
        app_settings.SUPABASE_SERVICE_ROLE_KEY = prev_srv
        app_settings.FRONTEND_URL = prev_front
        auth_service._EMAIL_SEND_TIMESTAMPS.clear()
        auth_service._SIGNUP_DEDUP_TIMESTAMPS.clear()

    monkeypatch.undo()

    # 2. Live Supabase refresh_token + revoked refresh_token 401 verification
    if app_settings.supabase_configured:
        email = f"cp_rt_{uuid.uuid4().hex[:8]}@gmail.com"
        uid = None
        try:
            adm = httpx.post(
                f"{app_settings.SUPABASE_URL}/auth/v1/admin/users",
                headers={
                    "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                    "Content-Type": "application/json",
                },
                json={"email": email, "password": "Password123!", "email_confirm": True, "user_metadata": {"full_name": "Refresh Tester"}},
                timeout=12.0,
            )
            assert adm.status_code in (200, 201), adm.text
            uid = adm.json()["id"]

            r_login = client.post("/api/auth/login", json={"email": email, "password": "Password123!"})
            assert r_login.status_code == 200, r_login.text
            rt = r_login.json().get("refresh_token")
            assert rt, "Login must return refresh_token for session persistence"
            assert r_login.json().get("expires_at")

            r_ref = client.post("/api/auth/refresh", json={"refresh_token": rt})
            assert r_ref.status_code == 200, r_ref.text
            new_tok = r_ref.json().get("access_token")
            assert new_tok

            r_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_tok}"})
            assert r_me.status_code == 200

            r_bad_ref = client.post("/api/auth/refresh", json={"refresh_token": "revoked-invalid-refresh-token"})
            assert r_bad_ref.status_code == 401
            assert r_bad_ref.json()["code"] == "refresh_token_invalid"
        finally:
            if uid:
                httpx.delete(
                    f"{app_settings.SUPABASE_URL}/auth/v1/admin/users/{uid}",
                    headers={
                        "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                        "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                    },
                    timeout=10.0,
                )


def test_extended_preferences_pagination_and_smart_prompt():
    import httpx
    from app.agents.job_hunter import _match_industries
    from app.agents.job_matcher import deterministic_match
    from app.agents.orchestrator import _heuristic_parse_command
    from app.config import settings as app_settings

    # 1. Verify smart default long prompt + short prompt command parsing
    default_prompt = (
        "@CareerPilot Find 20 relevant entry-level and fresher-friendly job opportunities in India "
        "based on my uploaded resume and saved preferences. Prioritize Python Developer, AI/ML Engineer, "
        "AI Engineer, AI Solution Development, Machine Learning Engineer, and Full Stack Developer roles."
    )
    p1 = _heuristic_parse_command(default_prompt)
    assert p1["intent"] == "find_jobs"
    assert p1["params"]["count"] == 20
    assert p1["params"]["role"] == "Python Developer"
    assert "India" in p1["params"]["location"]

    p2 = _heuristic_parse_command("@CareerPilot Find 30 AI/ML jobs")
    assert p2["intent"] == "find_jobs"
    assert p2["params"]["count"] == 30
    assert "AI/ML" in p2["params"]["role"]

    p3 = _heuristic_parse_command("@CareerPilot Find remote jobs")
    assert p3["intent"] == "find_jobs"
    assert p3["params"]["work_mode"] == "remote"

    p4 = _heuristic_parse_command("@CareerPilot Find fresher jobs in India")
    assert p4["intent"] == "find_jobs"
    assert p4["params"]["experience_level"] == "fresher"

    # 2. Verify expanded cities, mid-level override, and industry matching helpers
    assert "Artificial Intelligence" in _match_industries("We build generative AI & LLM systems", ["Artificial Intelligence", "Banking & Financial Services"])
    mid_match = deterministic_match(
        {
            "title": "AI Engineer",
            "company": "Kochi AI Labs",
            "location": "Kochi, Kerala, India",
            "description": "Looking for Python & LLM engineer with 2-3 years experience in Artificial Intelligence.",
            "required_skills": ["Python", "FastAPI"],
            "experience_required": "2-3 years",
            "source": "Greenhouse Career Page",
        },
        {"skills": ["Python", "FastAPI"], "education": [{"degree": "B.Tech"}]},
        {
            "target_roles": ["AI Engineer"],
            "preferred_locations": ["Kochi", "Patna"],
            "experience_level": "2-3 years",
            "preferred_industries": ["Artificial Intelligence"],
        },
    )
    assert mid_match["match_breakdown"]["stage_a_passed"] is True
    assert mid_match["match_breakdown"]["mandatory_eligibility_failed"] is False

    # 3. Verify extended preferences save/reload + conversation pagination + user isolation against live DB
    def _make_user(tag: str):
        em = f"cp_{tag}_{uuid.uuid4().hex[:7]}@gmail.com"
        uid = None
        if app_settings.supabase_configured:
            adm = httpx.post(
                f"{app_settings.SUPABASE_URL}/auth/v1/admin/users",
                headers={
                    "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                    "Content-Type": "application/json",
                },
                json={"email": em, "password": "Password123!", "email_confirm": True},
                timeout=12.0,
            )
            assert adm.status_code in (200, 201), adm.text
            uid = adm.json()["id"]
        else:
            r_reg = client.post("/api/auth/register", json={"email": em, "password": "Password123!", "full_name": tag})
            assert r_reg.status_code == 200
        r_log = client.post("/api/auth/login", json={"email": em, "password": "Password123!"})
        assert r_log.status_code == 200, r_log.text
        return uid, {"Authorization": f"Bearer {r_log.json()['access_token']}"}

    uid_a, uid_b = None, None
    try:
        uid_a, hdr_a = _make_user("pref_a")
        uid_b, hdr_b = _make_user("pref_b")

        r_put_a = client.put(
            "/api/preferences",
            headers=hdr_a,
            json={
                "target_roles": ["AI/ML Engineer", "LLM Engineer"],
                "skills": ["Python", "PyTorch", "LangChain"],
                "preferred_locations": ["Bengaluru", "Remote – India", "Patna"],
                "preferred_industries": ["Artificial Intelligence", "Software & SaaS"],
                "experience_level": "0-1 years",
                "work_mode": "hybrid",
                "work_modes": ["hybrid"],
                "employment_type": "full-time",
                "employment_types": ["Full-time", "Contract"],
                "salary_min": "6 LPA",
                "salary_max": "12 LPA",
            },
        )
        assert r_put_a.status_code == 200, r_put_a.text

        r_get_a = client.get("/api/profile", headers=hdr_a)
        assert r_get_a.status_code == 200
        pr_a = r_get_a.json()["preferences"]
        assert pr_a["target_roles"] == ["AI/ML Engineer", "LLM Engineer"]
        assert pr_a["preferred_industries"] == ["Artificial Intelligence", "Software & SaaS"]
        assert pr_a["employment_types"] == ["Full-time", "Contract"]
        assert pr_a["salary_min"] == "6 LPA"
        assert pr_a["salary_max"] == "12 LPA"

        # User B must NOT see User A's preferences or conversations
        r_get_b = client.get("/api/profile", headers=hdr_b)
        assert r_get_b.status_code == 200
        assert (r_get_b.json()["preferences"].get("target_roles") or []) == []

        # Create 3 chats for User A & verify paginated listing + fast snapshot load
        for idx in range(3):
            r_c = client.post("/api/conversations", headers=hdr_a, json={"title": f"Search Project {idx + 1}"})
            assert r_c.status_code == 200

        r_p1 = client.get("/api/conversations?limit=2&offset=0", headers=hdr_a)
        assert r_p1.status_code == 200
        assert len(r_p1.json()["conversations"]) == 2
        assert r_p1.json()["has_more"] is True

        r_p2 = client.get("/api/conversations?limit=2&offset=2", headers=hdr_a)
        assert r_p2.status_code == 200
        assert len(r_p2.json()["conversations"]) == 1
        assert r_p2.json()["has_more"] is False

        cid_0 = r_p1.json()["conversations"][0]["id"]
        r_snap = client.get(f"/api/conversations/{cid_0}?msg_limit=50&msg_offset=0", headers=hdr_a)
        assert r_snap.status_code == 200
        assert r_snap.json()["conversation"]["id"] == cid_0

        r_b_chats = client.get("/api/conversations", headers=hdr_b)
        assert len(r_b_chats.json()["conversations"]) == 0
    finally:
        for uid in [uid_a, uid_b]:
            if uid and app_settings.supabase_configured:
                httpx.delete(
                    f"{app_settings.SUPABASE_URL}/auth/v1/admin/users/{uid}",
                    headers={
                        "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                        "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                    },
                    timeout=10.0,
                )


def test_preferences_prompt_sync_and_job_search_resilience():
    """Verifies smart default prompt parsing, stale preference non-reuse, multi-source partial results, and honest zero-result handling."""
    import asyncio
    from unittest.mock import patch
    from app.agents import job_hunter
    from app.agents.orchestrator import _heuristic_parse_command, handle_careerpilot_command
    from app.config import settings as app_settings

    # 1. Full Smart Default Prompt (with 'Filter by' and 'Match jobs...') MUST route to find_jobs, NOT match_jobs/filter_jobs
    full_default = (
        "@CareerPilot Find 20 relevant entry-level and fresher-friendly job opportunities in India "
        "based on my uploaded resume and saved preferences. Prioritize Python Developer, AI/ML Engineer, "
        "AI Engineer, AI Solution Developer, Machine Learning Engineer, and Full Stack Developer roles. "
        "Match jobs against my skills and experience, show the best matches first."
    )
    p_def = _heuristic_parse_command(full_default)
    assert p_def["intent"] == "find_jobs", f"Expected find_jobs, got {p_def}"
    assert len(p_def["params"]["roles"]) == 6

    p_fintech = _heuristic_parse_command(
        "@CareerPilot Find 20 relevant fresher job opportunities in Patna, Remote India "
        "based on my uploaded resume and saved preferences. Prioritize Python Developer, and AI/ML Engineer roles. "
        "Filter by work mode: Remote, Hybrid; target industries: Finance & FinTech. Match jobs against my skills and experience."
    )
    assert p_fintech["intent"] == "find_jobs", f"Expected find_jobs, got {p_fintech}"
    assert p_fintech["params"]["roles"] == ["Python Developer", "AI/ML Engineer"]
    assert "Finance & FinTech" in p_fintech["params"]["industries"]
    assert "Patna" in p_fintech["params"]["location"]
    assert p_fintech["params"]["work_mode"] == "", "Multi-city + Remote India must not force remote-only"

    # 2. Preference updates without conversation_id MUST override older conversation snapshots
    em = f"cp_sync_{uuid.uuid4().hex[:7]}@gmail.com"
    uid = None
    if app_settings.supabase_configured:
        import httpx
        adm = httpx.post(
            f"{app_settings.SUPABASE_URL}/auth/v1/admin/users",
            headers={
                "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                "Content-Type": "application/json",
            },
            json={"email": em, "password": "Password123!", "email_confirm": True},
            timeout=12.0,
        )
        assert adm.status_code in (200, 201), adm.text
        uid = adm.json()["id"]
    else:
        r_reg = client.post("/api/auth/register", json={"email": em, "password": "Password123!", "full_name": "Sync Tester"})
        assert r_reg.status_code == 200
    r_log = client.post("/api/auth/login", json={"email": em, "password": "Password123!"})
    assert r_log.status_code == 200
    hdr = {"Authorization": f"Bearer {r_log.json()['access_token']}"}
    user_id = r_log.json()["user"]["id"]

    try:
        # Create chat & save Preference Set 1 tied to this chat
        cid = client.post("/api/conversations", headers=hdr, json={"title": "Search Project"}).json()["conversation"]["id"]
        r1 = client.put(
            "/api/preferences",
            headers=hdr,
            json={
                "target_roles": ["Python Developer", "Backend Developer"],
                "preferred_locations": ["Bengaluru"],
                "preferred_industries": ["Artificial Intelligence"],
                "experience_level": "fresher",
                "work_mode": "any",
                "work_modes": ["Remote", "Hybrid"],
                "employment_types": ["Full-time", "Internship"],
                "conversation_id": cid,
            },
        )
        assert r1.status_code == 200

        # Update account preferences globally WITHOUT conversation_id (simulating /preferences page)
        r2 = client.put(
            "/api/preferences",
            headers=hdr,
            json={
                "target_roles": ["Data Analyst", "Power BI Developer"],
                "preferred_locations": ["Patna", "Remote India"],
                "preferred_industries": ["Finance & FinTech", "Banking"],
                "experience_level": "entry",
                "work_mode": "any",
                "work_modes": [],
                "employment_types": ["Full-time"],
            },
        )
        assert r2.status_code == 200

        # Reloading old conversation snapshot MUST show the newly updated Set 2 preferences, NOT stale Set 1
        snap = client.get(f"/api/conversations/{cid}", headers=hdr).json()
        assert snap["preferences"]["target_roles"] == ["Data Analyst", "Power BI Developer"]
        assert snap["preferences"]["preferred_industries"] == ["Finance & FinTech", "Banking"]
        assert snap["preferences"]["preferred_locations"] == ["Patna", "Remote India"]

        # 3. Partial-source resilience + no salary drop + URL dedup + preference usage during discovery
        async def _fake_linkedin(*args, **kwargs):
            return [], {"source": "LinkedIn Jobs", "status": "rate_limited", "message": "HTTP 429", "count": 0}

        async def _fake_greenhouse(*args, **kwargs):
            return [
                {
                    "title": "Junior Data Analyst",
                    "company": "FinEdge India",
                    "location": "Remote - India",
                    "salary": "",
                    "experience_required": "Fresher / 0-1 years",
                    "posted_date": "2026-12-18",
                    "source": "Greenhouse Career Page",
                    "application_url": "https://boards.greenhouse.io/finedge/jobs/101?utm_source=test",
                    "description": "Data Analyst working on SQL, Python, Power BI dashboards for FinTech payments.",
                    "employment_type": "Full-time",
                },
                {
                    # Duplicate canonical URL (same job without utm_source)
                    "title": "Junior Data Analyst",
                    "company": "FinEdge India",
                    "location": "Remote - India",
                    "salary": "",
                    "experience_required": "0-1 years",
                    "posted_date": "2026-12-18",
                    "source": "Greenhouse Career Page",
                    "application_url": "https://boards.greenhouse.io/finedge/jobs/101",
                    "description": "Data Analyst working on SQL, Python, Power BI dashboards for FinTech payments.",
                    "employment_type": "Full-time",
                },
            ], {"source": "Greenhouse Career Pages", "status": "connected", "message": "OK", "count": 2}

        async def _empty_source(*args, **kwargs):
            return [], {"source": "Other", "status": "unavailable", "message": "Timeout", "count": 0}

        async def _fake_platform(name: str, url: str):
            return {"source": name, "status": "protected", "message": "Protected", "search_url": url, "count": 0}

        async def _fake_remote(*args, **kwargs):
            return [], []

        with (
            patch.object(job_hunter, "_fetch_linkedin_guest", side_effect=_fake_linkedin),
            patch.object(job_hunter, "_fetch_internshala_public", side_effect=_empty_source),
            patch.object(job_hunter, "_fetch_greenhouse_boards", side_effect=_fake_greenhouse),
            patch.object(job_hunter, "_fetch_lever_boards", side_effect=_empty_source),
            patch.object(job_hunter, "_fetch_ashby_boards", side_effect=_empty_source),
            patch.object(job_hunter, "_check_respectful_platform", side_effect=_fake_platform),
            patch.object(job_hunter, "_gather_remote_india_fallback", side_effect=_fake_remote),
        ):
            res_partial = asyncio.run(job_hunter.run_job_hunter(user_id=user_id, limit=20, conversation_id=cid))
            assert res_partial["total_found"] == 1
            assert res_partial["jobs"][0]["title"] == "Junior Data Analyst"
            assert res_partial["jobs"][0]["salary"] == ""
            assert any(s["status"] == "Rate limited" for s in res_partial["source_statuses"])

        # 4. Honest zero-results response (NEVER report 'Scored and ranked 0 jobs' or success)
        async def _zero_hunter(*args, **kwargs):
            return {
                "query": "Data Analyst",
                "location": "Patna, Remote India",
                "requested_limit": 20,
                "search_session_id": "zero_sess",
                "jobs": [],
                "total_found": 0,
                "exact_matches_count": 0,
                "relaxed_matches_count": 0,
                "expansion_note": "",
                "duplicates_flagged": 0,
                "excluded_jobs": [],
                "excluded_count": 4,
                "source_statuses": [{"source": "LinkedIn Jobs", "status": "Rate limited", "discovered": 0, "unique_retained": 0}],
            }

        async def _zero_hr(*args, **kwargs):
            return {"relevant_count": 0, "posts": [], "source_status": {}}

        with (
            patch("app.agents.orchestrator.run_job_hunter", side_effect=_zero_hunter),
            patch("app.agents.orchestrator.discover_hr_posts", side_effect=_zero_hr),
        ):
            chat_zero = client.post(
                "/api/chat",
                headers=hdr,
                json={"command": "@CareerPilot Find 20 Data Analyst jobs in Patna, Remote India", "conversation_id": cid},
            )
            assert chat_zero.status_code == 200
            body_z = chat_zero.json()
            assert body_z["action_data"]["zero_results"] is True
            assert body_z["action_data"]["retry_recommended"] is True
            assert "No matching opportunities" in body_z["message"]["content"]
            assert "Scored and ranked 0" not in body_z["message"]["content"]
    finally:
        if uid and app_settings.supabase_configured:
            import httpx
            httpx.delete(
                f"{app_settings.SUPABASE_URL}/auth/v1/admin/users/{uid}",
                headers={
                    "apikey": app_settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {app_settings.SUPABASE_SERVICE_ROLE_KEY}",
                },
                timeout=10.0,
            )




