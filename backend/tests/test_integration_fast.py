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
