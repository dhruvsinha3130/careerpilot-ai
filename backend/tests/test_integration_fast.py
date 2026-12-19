import io
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from docx import Document
from fastapi.testclient import TestClient

import app.database as db_mod
from app.config import settings as app_settings
from app.main import app
from app.services.llm_service import LLMNotConfiguredError

pytestmark = pytest.mark.integration


@pytest.fixture
def isolated_sqlite_client(tmp_path):
    prev_url = app_settings.SUPABASE_URL
    prev_anon = app_settings.SUPABASE_ANON_KEY
    prev_srv = app_settings.SUPABASE_SERVICE_ROLE_KEY
    prev_env = app_settings.APP_ENV
    prev_db_path = db_mod.DB_PATH
    prev_storage = db_mod.STORAGE_DIR

    test_db = tmp_path / "test_careerpilot.db"
    test_storage = tmp_path / "storage"
    test_storage.mkdir(parents=True, exist_ok=True)

    app_settings.SUPABASE_URL = ""
    app_settings.SUPABASE_ANON_KEY = ""
    app_settings.SUPABASE_SERVICE_ROLE_KEY = ""
    app_settings.APP_ENV = "development"
    db_mod.DB_PATH = test_db
    db_mod.STORAGE_DIR = test_storage
    db_mod.db._init_sqlite()

    try:
        yield TestClient(app)
    finally:
        app_settings.SUPABASE_URL = prev_url
        app_settings.SUPABASE_ANON_KEY = prev_anon
        app_settings.SUPABASE_SERVICE_ROLE_KEY = prev_srv
        app_settings.APP_ENV = prev_env
        db_mod.DB_PATH = prev_db_path
        db_mod.STORAGE_DIR = prev_storage


def _sample_docx() -> bytes:
    doc = Document()
    doc.add_paragraph("Riya Verma | Bangalore, India | riya@example.com")
    doc.add_paragraph("SKILLS: Python, FastAPI, LangChain, SQL, Docker, React")
    doc.add_paragraph("PROJECTS: Built AI Job Copilot using Python, FastAPI, and PostgreSQL.")
    doc.add_paragraph("EDUCATION: B.Tech in Computer Science (2024)")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_complete_preferences_discovery_matching_application_and_isolation(isolated_sqlite_client):
    client = isolated_sqlite_client
    em_a = f"user_a_{uuid.uuid4().hex[:6]}@example.com"
    em_b = f"user_b_{uuid.uuid4().hex[:6]}@example.com"

    r_reg_a = client.post("/api/auth/register", json={"email": em_a, "password": "Password123!", "full_name": "Riya Verma"})
    assert r_reg_a.status_code == 200, r_reg_a.text
    tok_a = r_reg_a.json()["access_token"]
    h_a = {"Authorization": f"Bearer {tok_a}"}

    r_reg_b = client.post("/api/auth/register", json={"email": em_b, "password": "Password123!", "full_name": "Other User"})
    assert r_reg_b.status_code == 200
    tok_b = r_reg_b.json()["access_token"]
    h_b = {"Authorization": f"Bearer {tok_b}"}

    # 1. Upload resume
    r_up = client.post(
        "/api/resumes/upload",
        headers=h_a,
        files={"file": ("Riya_Resume.docx", _sample_docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r_up.status_code == 200, r_up.text
    assert r_up.json()["resume"]["storage_verified"] is True

    # 2. Save multi-select preferences including industries, Bangalore, Remote India, work_modes, and custom keywords
    r_pref = client.put(
        "/api/preferences",
        headers=h_a,
        json={
            "target_roles": ["Python Developer", "AI/ML Engineer"],
            "preferred_industries": ["Artificial Intelligence", "Finance & FinTech"],
            "preferred_locations": ["Bangalore", "Remote India"],
            "experience_level": "entry",
            "work_modes": ["Remote", "Hybrid"],
            "employment_types": ["Full-time"],
            "additional_requirements": "FastAPI, LangChain",
        },
    )
    assert r_pref.status_code == 200, r_pref.text

    # Reload preferences & confirm persistence + User B isolation
    r_prof_a = client.get("/api/profile", headers=h_a)
    assert r_prof_a.status_code == 200
    assert r_prof_a.json()["preferences"]["target_roles"] == ["Python Developer", "AI/ML Engineer"]
    assert r_prof_a.json()["preferences"]["additional_requirements"] == "FastAPI, LangChain"
    r_prof_b = client.get("/api/profile", headers=h_b)
    assert r_prof_b.status_code == 200
    assert (r_prof_b.json()["preferences"].get("target_roles") or []) == []

    # 3. Mock external sources & LLM -> send simple "Find 20 jobs"
    mock_primary_jobs = [
        {
            "title": "Junior Python Backend Developer",
            "company": "Stripe India",
            "location": "Bengaluru, India",
            "salary": "",
            "experience_required": "",
            "posted_date": "2026-12-18",
            "source": "Greenhouse Career Page",
            "application_url": "https://boards.greenhouse.io/stripe/jobs/901",
            "description": "Python FastAPI LangChain SQL microservices role for FinTech systems.",
            "employment_type": "Full-time",
        },
        {
            "title": "Junior AI Engineer",
            "company": "Sarvam",
            "location": "Remote - India",
            "salary": "10-14 LPA",
            "experience_required": "0-1 years",
            "posted_date": "2026-12-18",
            "source": "Ashby Career Page",
            "application_url": "https://jobs.ashbyhq.com/sarvam/902",
            "description": "Generative AI and Python FastAPI engineering team.",
            "employment_type": "Full-time",
            "work_mode": "Remote",
        },
        # Duplicate URL should be deduped cleanly
        {
            "title": "Junior Python Backend Developer",
            "company": "Stripe India",
            "location": "Bengaluru, India",
            "salary": "",
            "experience_required": "",
            "posted_date": "2026-12-18",
            "source": "LinkedIn Jobs",
            "application_url": "https://boards.greenhouse.io/stripe/jobs/901?utm_source=linkedin",
            "description": "Python FastAPI LangChain SQL microservices role.",
            "employment_type": "Full-time",
        },
    ]
    mock_statuses = [
        {"source": "LinkedIn Jobs", "status": "Successfully searched", "count": 1},
        {"source": "Greenhouse Career Pages", "status": "Successfully searched", "count": 1},
        {"source": "Ashby Career Pages", "status": "Successfully searched", "count": 1},
    ]

    r_conv_create = client.post("/api/conversations", headers=h_a, json={"title": "Test Job Search"})
    assert r_conv_create.status_code == 200
    created_cid = r_conv_create.json()["conversation"]["id"]

    with patch("app.agents.job_hunter._gather_primary_india_boards", new=AsyncMock(return_value=(mock_primary_jobs, mock_statuses))), \
         patch("app.agents.job_hunter._fetch_linkedin_guest", new=AsyncMock(return_value=([], {"source": "LinkedIn Jobs", "status": "no_results", "count": 0}))), \
         patch("app.agents.job_hunter._gather_remote_india_fallback", new=AsyncMock(return_value=([], []))), \
         patch("app.agents.job_hunter._check_respectful_platform", new=AsyncMock(return_value={"source": "Naukri.com", "status": "protected", "message": "Login required", "search_url": "https://www.naukri.com", "count": 0})), \
         patch("app.agents.orchestrator.discover_hr_posts", new=AsyncMock(return_value={"relevant_count": 0, "posts": []})), \
         patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_chat = client.post("/api/chat", headers=h_a, json={"command": "Find 20 jobs", "conversation_id": created_cid})

    assert r_chat.status_code == 200, r_chat.text
    ad = r_chat.json()["action_data"]
    assert ad["intent"] == "find_jobs"
    assert ad["zero_results"] is False
    assert ad["jobs_count"] == 2
    assert len(ad["jobs"]) == 2
    assert all(j["match_breakdown"]["score_calculated"] is True for j in ad["jobs"])
    cid = ad["conversation_id"]

    # Verify durable search_run was saved and is retrievable via API
    assert ad.get("search_run") is not None
    run_id = ad["search_run"]["run_id"]
    r_run = client.get(f"/api/search-runs/{run_id}", headers=h_a)
    assert r_run.status_code == 200, r_run.text
    assert r_run.json()["search_run"]["status"] == "completed"
    assert r_run.json()["search_run"]["results_count"] == 2
    assert client.get(f"/api/search-runs/{run_id}", headers=h_b).status_code == 404

    r_conv_run = client.get(f"/api/conversations/{cid}/search-run", headers=h_a)
    assert r_conv_run.status_code == 200
    assert r_conv_run.json()["search_run"]["run_id"] == run_id

    # Check activities recorded genuinely
    r_act = client.get("/api/activities", headers=h_a)
    assert r_act.status_code == 200
    act_names = {a["agent_name"] for a in r_act.json()["activities"]}
    assert {"CareerPilot", "Job Hunter", "Job Matcher"}.issubset(act_names)

    # 4. Complete downstream workflow: select -> company/HR -> tailor resume -> outreach draft (never auto-sent) -> status -> interview
    jid = ad["jobs"][0]["id"]
    r_sel = client.post("/api/jobs/bulk-select", headers=h_a, json={"job_ids": [jid], "selected": True, "conversation_id": cid})
    assert r_sel.status_code == 200

    with patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_comp = client.post("/api/companies/research", headers=h_a, json={"job_ids": [jid], "conversation_id": cid})
        assert r_comp.status_code == 200, r_comp.text

        r_cust = client.post("/api/resumes/customize", headers=h_a, json={"job_ids": [jid], "conversation_id": cid})
        assert r_cust.status_code == 200, r_cust.text

        contacts_list = client.get("/api/contacts", headers=h_a).json()["contacts"]
        if contacts_list:
            cid_contact = contacts_list[0]["id"]
            assert client.put(f"/api/contacts/{cid_contact}/approval", headers=h_a, json={"approval_status": "approved"}).status_code == 200
            r_out = client.post("/api/outreach/generate", headers=h_a, json={"job_ids": [jid], "contact_ids": [cid_contact], "conversation_id": cid})
            assert r_out.status_code == 200, r_out.text
            # Drafted only — never auto-sent
            assert all(o.get("status") != "Sent" for o in r_out.json().get("outreach", []))

        r_iv = client.post("/api/interview/prep-kit", headers=h_a, json={"job_id": jid, "conversation_id": cid})
        assert r_iv.status_code == 200, r_iv.text

    r_stat = client.put(f"/api/jobs/{jid}/status", headers=h_a, json={"application_status": "Applied"})
    assert r_stat.status_code == 200

    # User B must see zero jobs & zero conversations
    assert client.get("/api/jobs", headers=h_b).json()["jobs"] == []
    assert client.get("/api/conversations", headers=h_b).json()["conversations"] == []


def test_txt_upload_cache_reuse_and_replace_clears_stale_skills(isolated_sqlite_client):
    client = isolated_sqlite_client
    em = f"txt_user_{uuid.uuid4().hex[:6]}@example.com"
    reg = client.post("/api/auth/register", json={"email": em, "password": "Password123!", "full_name": "TXT Candidate"})
    assert reg.status_code == 200
    h = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    txt1 = (
        "Kavya Nair\n"
        "Pune, India | kavya@example.com\n"
        "SKILLS: Python, Django, PostgreSQL\n"
        "PROJECTS: Invoice Tracker built with Python and Django.\n"
        "EDUCATION: MCA, Pune University (2025)\n"
    ).encode("utf-8")

    # 1. Upload .txt resume
    r1 = client.post("/api/resumes/upload", headers=h, files={"file": ("Kavya_v1.txt", txt1, "text/plain")})
    assert r1.status_code == 200, r1.text
    res1 = r1.json()["resume"]
    assert res1["file_type"] == "txt"
    assert res1["extraction_status"] in ("succeeded", "partial")
    assert res1["storage_verified"] is True
    assert any("python" in s.lower() for s in (res1["structured_data"].get("skills") or []))

    # 2. Re-upload identical bytes -> cache reuse keeps same extracted content_hash
    r2 = client.post("/api/resumes/upload", headers=h, files={"file": ("Kavya_v1_copy.txt", txt1, "text/plain")})
    assert r2.status_code == 200, r2.text
    res2 = r2.json()["resume"]
    assert res2["structured_data"]["_file_meta"]["content_hash"] == res1["structured_data"]["_file_meta"]["content_hash"]

    # 3. Replace with a completely different skill stack -> old Django skill must NOT linger in profile
    txt2 = (
        "Kavya Nair\n"
        "Hyderabad, India | kavya@example.com\n"
        "SKILLS: React, TypeScript, Next.js\n"
        "EDUCATION: MCA, Pune University (2025)\n"
    ).encode("utf-8")
    r3 = client.post(
        "/api/resumes/upload?replace=true",
        headers=h,
        files={"file": ("Kavya_v2.txt", txt2, "text/plain")},
    )
    assert r3.status_code == 200, r3.text
    prof_skills = [s.lower() for s in (r3.json()["profile"].get("skills") or [])]
    assert "react" in prof_skills or "typescript" in prof_skills
    assert "django" not in prof_skills


def test_zero_results_search_honest_reporting(isolated_sqlite_client):
    client = isolated_sqlite_client
    em = f"zero_u_{uuid.uuid4().hex[:6]}@example.com"
    tok = client.post("/api/auth/register", json={"email": em, "password": "Password123!", "full_name": "Zero Tester"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}

    with patch("app.agents.job_hunter._gather_primary_india_boards", new=AsyncMock(return_value=([], [{"source": "LinkedIn Jobs", "status": "rate_limited", "message": "HTTP 429", "count": 0}]))), \
         patch("app.agents.job_hunter._fetch_linkedin_guest", new=AsyncMock(return_value=([], {"source": "LinkedIn Jobs", "status": "rate_limited", "message": "HTTP 429", "count": 0}))), \
         patch("app.agents.job_hunter._gather_remote_india_fallback", new=AsyncMock(return_value=([], []))), \
         patch("app.agents.job_hunter._check_respectful_platform", new=AsyncMock(return_value={"source": "Naukri.com", "status": "protected", "message": "Restricted", "search_url": "https://www.naukri.com", "count": 0})), \
         patch("app.agents.orchestrator.discover_hr_posts", new=AsyncMock(return_value={"relevant_count": 0, "posts": []})), \
         patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_chat = client.post("/api/chat", headers=h, json={"command": "Find 20 jobs"})

    assert r_chat.status_code == 200, r_chat.text
    ad = r_chat.json()["action_data"]
    assert ad["zero_results"] is True
    assert ad["retry_recommended"] is True
    assert ad["jobs_count"] == 0


def test_phase1_remote_work_mode_preferences_and_followup_search(isolated_sqlite_client):
    client = isolated_sqlite_client
    em = f"remote_da_{uuid.uuid4().hex[:6]}@example.com"
    tok = client.post("/api/auth/register", json={"email": em, "password": "Password123!", "full_name": "Ananya Roy"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}

    # Upload SQL / Data Analyst resume (non-Python role)
    da_txt = (
        "Ananya Roy\n"
        "Pune, India | ananya@example.com\n"
        "SKILLS: SQL, Power BI, Tableau, Statistics, Excel\n"
        "PROJECTS: Ecommerce Cohort Analytics using SQL and Power BI.\n"
        "EDUCATION: B.Sc Data Science (2025)\n"
    ).encode("utf-8")
    r_up = client.post("/api/resumes/upload", headers=h, files={"file": ("Ananya_DA.txt", da_txt, "text/plain")})
    assert r_up.status_code == 200, r_up.text

    def _mock_remote_and_pune(*_a, **_kw):
        return [
            {
                "title": "Junior Data Analyst",
                "company": "FinSight Pune",
                "location": "Remote - India",
                "work_mode": "Remote",
                "posted_date": "2026-12-01",  # Older than 3 days — must NOT be hidden when user says "latest"
                "source": "Greenhouse Career Page",
                "application_url": "https://boards.greenhouse.io/finsight/jobs/101",
                "description": "Entry level Data Analyst using SQL and Power BI dashboards.",
                "employment_type": "Full-time",
            },
            {
                "title": "Data Analyst Intern",
                "company": "LocalOnsite Co",
                "location": "Pune, India",
                "work_mode": "Onsite",
                "posted_date": "2026-12-18",
                "source": "Internshala",
                "application_url": "https://internshala.com/internship/detail/102",
                "description": "Onsite Data Analyst internship in Pune with SQL and Tableau.",
                "employment_type": "Internship",
            },
        ], [{"source": "Greenhouse Career Pages", "status": "connected", "count": 2}]

    # 1. Empty work_modes + location="Remote India" (previously raised NameError: eff_work_modes)
    with patch("app.agents.job_hunter._gather_primary_india_boards", new=AsyncMock(side_effect=_mock_remote_and_pune)), \
         patch("app.agents.job_hunter._fetch_linkedin_guest", new=AsyncMock(return_value=([], {"source": "LinkedIn Jobs", "status": "no_results", "count": 0}))), \
         patch("app.agents.job_hunter._gather_remote_india_fallback", new=AsyncMock(return_value=([], []))), \
         patch("app.agents.job_hunter._check_respectful_platform", new=AsyncMock(return_value={"source": "Naukri.com", "status": "protected", "count": 0})), \
         patch("app.agents.orchestrator.discover_hr_posts", new=AsyncMock(return_value={"relevant_count": 0, "posts": []})), \
         patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_remote_empty = client.post(
            "/api/chat",
            headers=h,
            json={"command": "Find the latest 50 fresher Data Analyst jobs in Remote India"},
        )

    assert r_remote_empty.status_code == 200, r_remote_empty.text
    ad1 = r_remote_empty.json()["action_data"]
    assert ad1.get("error") is None
    assert ad1["jobs_count"] == 1  # Remote-only kept FinSight Remote, filtered LocalOnsite Co cleanly
    assert ad1["jobs"][0]["title"] == "Junior Data Analyst"
    assert ad1["jobs"][0]["match_breakdown"]["role_mismatch_failed"] is False
    assert ad1["jobs"][0]["match_score"] >= 50

    # 2. Populated multi-select work_modes + Exclude shown companies follow-up keeps role & excludes FinSight Pune
    r_pref = client.put(
        "/api/preferences",
        headers=h,
        json={
            "target_roles": ["Data Analyst"],
            "preferred_locations": ["Pune", "Remote India"],
            "work_modes": ["Remote", "Hybrid"],
            "experience_level": "entry",
        },
    )
    assert r_pref.status_code == 200

    with patch("app.agents.job_hunter._gather_primary_india_boards", new=AsyncMock(side_effect=_mock_remote_and_pune)), \
         patch("app.agents.job_hunter._fetch_linkedin_guest", new=AsyncMock(return_value=([], {"source": "LinkedIn Jobs", "status": "no_results", "count": 0}))), \
         patch("app.agents.job_hunter._gather_remote_india_fallback", new=AsyncMock(return_value=([], []))), \
         patch("app.agents.job_hunter._check_respectful_platform", new=AsyncMock(return_value={"source": "Naukri.com", "status": "protected", "count": 0})), \
         patch("app.agents.orchestrator.discover_hr_posts", new=AsyncMock(return_value={"relevant_count": 0, "posts": []})), \
         patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_excl = client.post(
            "/api/chat",
            headers=h,
            json={"command": "Exclude companies already shown and find 20 more jobs", "conversation_id": ad1["conversation_id"]},
        )
    assert r_excl.status_code == 200, r_excl.text
    ad2 = r_excl.json()["action_data"]
    assert ad2.get("error") is None
    assert all(j["company"] != "FinSight Pune" for j in ad2["jobs"])
    assert any(j["company"] == "LocalOnsite Co" for j in ad2["jobs"])


def test_phase1_search_failure_marks_search_run_failed(isolated_sqlite_client):
    client = isolated_sqlite_client
    em = f"fail_u_{uuid.uuid4().hex[:6]}@example.com"
    tok = client.post("/api/auth/register", json={"email": em, "password": "Password123!", "full_name": "Failure Tester"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}

    r_conv = client.post("/api/conversations", headers=h, json={"title": "Failure Check"})
    assert r_conv.status_code == 200
    cid = r_conv.json()["conversation"]["id"]

    # Case A: failure during run_job_hunter marks search_run as failed (not stuck as running)
    with patch("app.agents.orchestrator.run_job_hunter", new=AsyncMock(side_effect=RuntimeError("Upstream board failure"))):
        r_fail1 = client.post("/api/chat", headers=h, json={"command": "Find 20 Data Analyst jobs in Pune", "conversation_id": cid})
    assert r_fail1.status_code == 200
    ad_fail1 = r_fail1.json()["action_data"]
    assert ad_fail1["search_run"]["status"] == "failed"
    assert "Upstream board failure" in ad_fail1["search_run"]["error"]
    r_conv_run1 = client.get(f"/api/conversations/{cid}/search-run", headers=h)
    assert r_conv_run1.status_code == 200
    assert r_conv_run1.json()["search_run"]["status"] == "failed"

    # Case B: failure during score_jobs_for_user AFTER discovery ALSO marks search_run as failed
    fake_discovery = {
        "query": "Data Analyst",
        "location": "Pune",
        "requested_limit": 20,
        "jobs": [{"id": "job-1", "title": "Data Analyst", "company": "Acme", "location": "Pune"}],
        "total_found": 1,
        "raw_retrieved_count": 1,
        "duplicates_flagged": 0,
        "excluded_count": 0,
        "excluded_jobs": [],
        "source_statuses": [],
        "skills_used": ["SQL"],
        "roles_used": ["Data Analyst"],
    }
    with patch("app.agents.orchestrator.run_job_hunter", new=AsyncMock(return_value=fake_discovery)), \
         patch("app.agents.orchestrator.score_jobs_for_user", new=AsyncMock(side_effect=RuntimeError("Matcher persistence error"))):
        r_fail2 = client.post("/api/chat", headers=h, json={"command": "Find 20 Data Analyst jobs in Pune", "conversation_id": cid})
    assert r_fail2.status_code == 200
    ad_fail2 = r_fail2.json()["action_data"]
    assert ad_fail2["search_run"]["status"] == "failed"
    assert "Matcher persistence error" in ad_fail2["search_run"]["error"]
    r_conv_run2 = client.get(f"/api/conversations/{cid}/search-run", headers=h)
    assert r_conv_run2.status_code == 200
    assert r_conv_run2.json()["search_run"]["status"] == "failed"


def test_phase3_resume_endpoints_downloads_and_conversation_scoping(isolated_sqlite_client):
    client = isolated_sqlite_client
    em = f"phase3_{uuid.uuid4().hex[:6]}@example.com"
    tok = client.post("/api/auth/register", json={"email": em, "password": "Password123!", "full_name": "Meera Nair"}).json()["access_token"]
    h = {"Authorization": f"Bearer {tok}"}

    # 1. Create two conversations with distinct resumes & verify analyze_resume/match_jobs respect conversation_id
    r_c1 = client.post("/api/conversations", headers=h, json={"title": "Conv One"})
    r_c2 = client.post("/api/conversations", headers=h, json={"title": "Conv Two"})
    assert r_c1.status_code == 200 and r_c2.status_code == 200
    cid1 = r_c1.json()["conversation"]["id"]
    cid2 = r_c2.json()["conversation"]["id"]

    txt_c1 = (
        "Meera Nair\nPune, India | meera@example.com\n"
        "SKILLS: Java, Spring Boot, Microservices, PostgreSQL\n"
        "PROJECTS: Banking Ledger Service using Java and Spring Boot.\n"
        "EDUCATION: B.Tech Computer Science (2024)\n"
    ).encode("utf-8")
    r_up1 = client.post(
        f"/api/resumes/upload?conversation_id={cid1}",
        headers=h,
        files={"file": ("Meera_Java.txt", txt_c1, "text/plain")},
    )
    assert r_up1.status_code == 200, r_up1.text
    rid1 = r_up1.json()["resume"]["id"]

    # Verify list_resumes checks extracted_text properly
    r_list = client.get("/api/resumes", headers=h)
    assert r_list.status_code == 200
    listed = next(r for r in r_list.json()["resumes"] if r["id"] == rid1)
    assert listed["extraction_status"] in ("succeeded", "partial")

    # 2. PUT /api/resumes/{id} on master resume syncs edits to profiles table cleanly (id conflict key, not user_id)
    updated_sd = dict(listed["structured_data"])
    updated_sd["skills"] = ["Java", "Spring Boot", "PostgreSQL", "Kafka"]
    r_put = client.put(
        f"/api/resumes/{rid1}",
        headers=h,
        json={"summary": "Backend Java & Kafka fresher.", "skills": ["Java", "Spring Boot", "PostgreSQL", "Kafka"], "structured_data": updated_sd},
    )
    assert r_put.status_code == 200, r_put.text
    r_prof = client.get("/api/profile", headers=h)
    assert r_prof.status_code == 200
    assert "Kafka" in (r_prof.json()["profile"].get("skills") or [])

    # 3. Conversation-scoped analyze_resume uses cid1's Java resume even if another resume is uploaded later for cid2
    txt_c2 = (
        "Meera Nair\nPune, India | meera@example.com\n"
        "SKILLS: Go, Kubernetes, Terraform\n"
        "EDUCATION: B.Tech Computer Science (2024)\n"
    ).encode("utf-8")
    r_up2 = client.post(
        f"/api/resumes/upload?conversation_id={cid2}",
        headers=h,
        files={"file": ("Meera_Go.txt", txt_c2, "text/plain")},
    )
    assert r_up2.status_code == 200

    with patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_an1 = client.post("/api/chat", headers=h, json={"command": "Analyze my resume", "conversation_id": cid1})
    assert r_an1.status_code == 200, r_an1.text
    assert "Kafka" in r_an1.json()["message"]["content"] or "Spring Boot" in r_an1.json()["message"]["content"]

    # 4. Search 50 jobs -> customize resume -> download PDF & DOCX with ?fmt=pdf / ?fmt=docx
    mock_multi = [
        {
            "title": "Junior Java Spring Developer",
            "company": "FinCore Labs",
            "location": "Pune, India",
            "work_mode": "Hybrid",
            "posted_date": "",
            "source": "Greenhouse Career Page",
            "application_url": "https://boards.greenhouse.io/fincore/jobs/701",
            "description": "Entry level Java, Spring Boot, PostgreSQL, and Kafka backend services in Pune.",
            "employment_type": "Full-time",
        }
    ]
    with patch("app.agents.job_hunter._gather_primary_india_boards", new=AsyncMock(return_value=(mock_multi, [{"source": "Greenhouse Career Pages", "status": "connected", "count": 1}]))), \
         patch("app.agents.job_hunter._fetch_linkedin_guest", new=AsyncMock(return_value=([], {"source": "LinkedIn Jobs", "status": "no_results", "count": 0}))), \
         patch("app.agents.job_hunter._gather_remote_india_fallback", new=AsyncMock(return_value=([], []))), \
         patch("app.agents.job_hunter._check_respectful_platform", new=AsyncMock(return_value={"source": "Naukri.com", "status": "protected", "count": 0})), \
         patch("app.agents.orchestrator.discover_hr_posts", new=AsyncMock(return_value={"relevant_count": 0, "posts": []})), \
         patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_search = client.post("/api/chat", headers=h, json={"command": "Find the latest 50 fresher Java Developer jobs in Pune", "conversation_id": cid1})
    assert r_search.status_code == 200, r_search.text
    ad_s = r_search.json()["action_data"]
    assert ad_s["jobs_count"] == 1
    jid = ad_s["jobs"][0]["id"]

    # Match jobs explicitly inside cid1
    with patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_match = client.post("/api/chat", headers=h, json={"command": "Match and rank jobs", "conversation_id": cid1})
    assert r_match.status_code == 200
    assert "Scored and ranked" in r_match.json()["message"]["content"]

    # Tailor resume & verify binary PDF / DOCX downloads
    with patch("app.services.llm_service.llm_service.generate_json", new=AsyncMock(side_effect=LLMNotConfiguredError("mocked"))):
        r_cust = client.post("/api/resumes/customize", headers=h, json={"job_ids": [jid], "conversation_id": cid1})
    assert r_cust.status_code == 200, r_cust.text
    cust_id = r_cust.json()["resumes"][0]["id"]

    dl_pdf = client.get(f"/api/resumes/{cust_id}/download?fmt=pdf", headers=h)
    assert dl_pdf.status_code == 200
    assert dl_pdf.headers["content-type"].startswith("application/pdf")
    assert dl_pdf.content.startswith(b"%PDF-")

    dl_docx = client.get(f"/api/resumes/{cust_id}/download?fmt=docx", headers=h)
    assert dl_docx.status_code == 200
    assert "wordprocessingml" in dl_docx.headers["content-type"]
    assert dl_docx.content.startswith(b"PK")

    # Restore full conversation snapshot & verify messages, resume, jobs, customized resume & search_run persist
    r_snap = client.get(f"/api/conversations/{cid1}", headers=h)
    assert r_snap.status_code == 200
    snap = r_snap.json()
    assert len(snap["jobs"]) == 1
    assert len(snap["customized_resumes"]) == 1
    assert snap["latest_search_run"]["status"] == "completed"
    assert snap["resume"]["id"] == rid1


def test_phase4_auth_signup_verify_refresh_and_rate_limit_resilience(monkeypatch):
    import httpx
    from app.services import auth_service

    client = TestClient(app)
    auth_service._EMAIL_SEND_TIMESTAMPS.clear()
    auth_service._SIGNUP_DEDUP_TIMESTAMPS.clear()

    class _FakeResp:
        def __init__(self, status_code: int, body: dict):
            self.status_code = status_code
            self._body = body
            self.content = b"1"
            self.headers = {}

        def json(self):
            return self._body

    uid = str(uuid.uuid4())
    refresh_calls = []

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            if "/auth/v1/signup" in url:
                em = kwargs["json"]["email"]
                if "quota" in em:
                    return _FakeResp(429, {"error_code": "over_email_send_rate_limit", "msg": "email rate limit exceeded"})
                return _FakeResp(200, {"user": {"id": uid, "email": em, "identities": [{"id": "i1"}]}, "access_token": None})
            if "/auth/v1/resend" in url:
                return _FakeResp(200, {})
            if "/auth/v1/verify" in url:
                return _FakeResp(
                    200,
                    {
                        "access_token": "tok_v1",
                        "refresh_token": "rt_v1",
                        "expires_in": 3600,
                        "user": {"id": uid, "email": "authflow@example.com", "user_metadata": {"full_name": "Auth Tester"}},
                    },
                )
            if "/auth/v1/token?grant_type=refresh_token" in url:
                rt = kwargs["json"]["refresh_token"]
                refresh_calls.append(rt)
                if rt == "rt_v1":
                    return _FakeResp(
                        200,
                        {
                            "access_token": "tok_v2",
                            "refresh_token": "rt_v2",
                            "expires_in": 3600,
                            "user": {"id": uid, "email": "authflow@example.com", "user_metadata": {"full_name": "Auth Tester"}},
                        },
                    )
                if rt == "rt_rate_limited":
                    return _FakeResp(429, {"msg": "Too many requests"})
                return _FakeResp(400, {"error_description": "Invalid Refresh Token"})
            return _FakeResp(400, {"msg": "unexpected"})

        async def get(self, url, **kwargs):
            if "/auth/v1/user" in url:
                auth_h = (kwargs.get("headers") or {}).get("Authorization", "")
                if "tok_rate_limited" in auth_h:
                    return _FakeResp(429, {"msg": "Rate limited"})
                if "tok_timeout" in auth_h:
                    raise httpx.ReadTimeout("Transient timeout")
                return _FakeResp(401, {"msg": "invalid token"})
            return _FakeResp(404, {})

    monkeypatch.setattr(auth_service.httpx, "AsyncClient", _FakeAsyncClient)
    prev_url, prev_anon, prev_srv = app_settings.SUPABASE_URL, app_settings.SUPABASE_ANON_KEY, app_settings.SUPABASE_SERVICE_ROLE_KEY
    prev_front = app_settings.FRONTEND_URL
    try:
        app_settings.SUPABASE_URL = "https://mock.supabase.co"
        app_settings.SUPABASE_ANON_KEY = "mock-anon"
        app_settings.SUPABASE_SERVICE_ROLE_KEY = "mock-srv"
        app_settings.FRONTEND_URL = "https://careerpilot.example.com"

        # Health probe doesn't block or expose secrets; config stays fail-closed
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert "mock-srv" not in r_health.text

        # Signup requires confirmation & rejects email rate limit honestly
        r_reg = client.post("/api/auth/register", json={"email": "authflow@example.com", "password": "Password123!", "full_name": "Auth Tester"})
        assert r_reg.status_code == 200
        assert r_reg.json()["requires_email_confirmation"] is True

        r_quota = client.post("/api/auth/register", json={"email": "quota@example.com", "password": "Password123!"})
        assert r_quota.status_code == 429
        assert r_quota.json()["code"] == "email_rate_limit_exceeded"

        # Cooldown enforced cleanly on repeat resend
        assert client.post("/api/auth/resend", json={"email": "authflow@example.com"}).status_code == 200
        assert client.post("/api/auth/resend", json={"email": "authflow@example.com"}).status_code == 429

        # PKCE code without verifier remains fail-closed (never bypasses verification)
        r_pkce_fail = client.post("/api/auth/verify", json={"code": "no-verifier-code"})
        assert r_pkce_fail.status_code == 400
        assert r_pkce_fail.json()["code"] == "pkce_verifier_missing"

        # Valid token_hash verifies & rotates session cleanly
        r_ver = client.post("/api/auth/verify", json={"token_hash": "valid_hash", "type": "signup"})
        assert r_ver.status_code == 200
        assert r_ver.json()["access_token"] == "tok_v1"
        assert r_ver.json()["refresh_token"] == "rt_v1"

        # Refresh token rotation succeeds once, rejects replay of single-use rt_v1? Wait: rotated rt_v2 issued
        r_ref = client.post("/api/auth/refresh", json={"refresh_token": "rt_v1"})
        assert r_ref.status_code == 200
        assert r_ref.json()["access_token"] == "tok_v2"
        assert r_ref.json()["refresh_token"] == "rt_v2"

        # Already-used / invalid refresh token returns 401 refresh_token_invalid
        r_bad_ref = client.post("/api/auth/refresh", json={"refresh_token": "rt_revoked"})
        assert r_bad_ref.status_code == 401
        assert r_bad_ref.json()["code"] == "refresh_token_invalid"

        # Provider 429 or timeout during verify/refresh preserves session with 503 (never false 401 logout)
        assert client.post("/api/auth/refresh", json={"refresh_token": "rt_rate_limited"}).status_code == 503
        assert client.get("/api/auth/me", headers={"Authorization": "Bearer tok_rate_limited"}).status_code == 503
        assert client.get("/api/auth/me", headers={"Authorization": "Bearer tok_timeout"}).status_code == 503
    finally:
        app_settings.SUPABASE_URL = prev_url
        app_settings.SUPABASE_ANON_KEY = prev_anon
        app_settings.SUPABASE_SERVICE_ROLE_KEY = prev_srv
        app_settings.FRONTEND_URL = prev_front
        auth_service._EMAIL_SEND_TIMESTAMPS.clear()
        auth_service._SIGNUP_DEDUP_TIMESTAMPS.clear()
