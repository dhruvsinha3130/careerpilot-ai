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

        # 13.7 V2/V3 Upgrades: Eligibility Codes, Route Classifier, Mandatory Failure Gate, HR Radar, LinkedIn OAuth Status
        from app.agents.job_hunter import analyze_experience_eligibility, classify_application_route_url, classify_freshness
        assert classify_freshness("Today")[0] == "Posted within the last 24 hours"
        assert classify_freshness("")[0] == "Posting date unavailable"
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
