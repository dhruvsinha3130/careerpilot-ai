import ast
import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from app.agents import job_hunter as jh
from app.agents import job_matcher as jm
from app.agents.orchestrator import _heuristic_parse_command
from app.config import settings as app_settings

pytestmark = pytest.mark.unit


def test_python312_annotations_across_all_backend_modules():
    """Ensure every module under backend/app evaluates annotations eagerly without PEP 649 NameErrors."""
    app_root = Path(__file__).resolve().parent.parent / "app"
    issues = []
    for path in sorted(app_root.rglob("*.py")):
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
        has_future = any(
            isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names)
            for n in tree.body
        )
        if has_future:
            continue
        rel = path.relative_to(app_root.parent)
        mod = __import__(".".join(rel.with_suffix("").parts), fromlist=["*"])

        class _CheckVisitor(ast.NodeVisitor):
            def __init__(self, ns):
                self.ns = ns

            def _eval_ann(self, node, ctx):
                try:
                    eval(compile(ast.unparse(node), str(path), "eval"), self.ns)
                except Exception as exc:
                    issues.append(f"{rel}:{node.lineno} {ctx}: {exc}")

            def visit_FunctionDef(self, node):
                for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                    if arg.annotation:
                        self._eval_ann(arg.annotation, f"{node.name}({arg.arg})")
                if node.returns:
                    self._eval_ann(node.returns, f"{node.name}->")
                self.generic_visit(node)

            def visit_AsyncFunctionDef(self, node):
                self.visit_FunctionDef(node)

            def visit_AnnAssign(self, node):
                self._eval_ann(node.annotation, "AnnAssign")

            def visit_ClassDef(self, node):
                cls_obj = self.ns.get(node.name)
                cls_ns = {**self.ns, **getattr(cls_obj, "__dict__", {})}
                sub = _CheckVisitor(cls_ns)
                for item in node.body:
                    sub.visit(item)

        v = _CheckVisitor(mod.__dict__)
        for item in tree.body:
            v.visit(item)

    assert issues == [], f"Python 3.12 annotation evaluation failures: {issues}"


def test_simple_workflow_command_parsing():
    p_simple = _heuristic_parse_command("Find 20 jobs")
    assert p_simple["intent"] == "find_jobs"
    assert p_simple["params"]["count"] == 20
    assert p_simple["params"]["role"] == ""
    assert p_simple["params"]["location"] == ""

    p_py = _heuristic_parse_command("Find 20 Python jobs")
    assert p_py["intent"] == "find_jobs"
    assert p_py["params"]["role"] == "Python Developer"

    p_aiml = _heuristic_parse_command("Find 20 AI/ML jobs")
    assert p_aiml["intent"] == "find_jobs"
    assert p_aiml["params"]["role"] == "AI/ML Engineer"

    p_remote = _heuristic_parse_command("Find remote jobs")
    assert p_remote["intent"] == "find_jobs"
    assert p_remote["params"]["work_mode"] == "remote"

    p_fresher = _heuristic_parse_command("Find fresher jobs in India")
    assert p_fresher["intent"] == "find_jobs"
    assert p_fresher["params"]["experience_level"] == "fresher"
    assert p_fresher["params"]["location"] == "India"


def test_bounded_sources_preserve_healthy_results_when_one_times_out():
    async def _slow_source(*_a, **_kw):
        await asyncio.sleep(0.4)
        return [], {"source": "LinkedIn Jobs", "status": "unavailable", "count": 0}

    async def _fast_gh(*_a, **_kw):
        return [
            {
                "title": "Backend Python Engineer",
                "company": "RazorpayTest",
                "location": "Bengaluru, India",
                "salary": "",
                "experience_required": "",
                "posted_date": "2026-12-18",
                "source": "Greenhouse Career Page",
                "application_url": "https://boards.greenhouse.io/demo/jobs/1",
                "description": "Python FastAPI backend engineering role in Bengaluru.",
                "employment_type": "Full-time",
            }
        ], {"source": "Greenhouse Career Pages", "status": "connected", "count": 1}

    async def _run():
        res_slow, res_fast = await asyncio.gather(
            jh._run_bounded_source("LinkedIn Jobs", _slow_source(), timeout_s=0.05),
            jh._run_bounded_source("Greenhouse Career Pages", _fast_gh(), timeout_s=2.0),
        )
        assert res_slow[0] == []
        assert res_slow[1]["status"] == "Temporarily unavailable"
        assert len(res_fast[0]) == 1
        assert jh._with_honest_status(res_fast[1])["status"] == "Successfully searched"

    asyncio.run(_run())


def test_query_term_matching_filters_unrelated_titles():
    assert jh._matches_query_terms("AI/ML Engineer, Data Analyst", "Applied Scientist - ML", "PyTorch Python") is True
    assert jh._matches_query_terms("Python Developer", "Backend Developer", "FastAPI microservices") is True
    assert jh._matches_query_terms("AI/ML Engineer, Data Analyst", "Area Collections Manager", "Cred data fintech") is False
    assert jh._matches_query_terms("AI/ML Engineer, Data Analyst", "Engagement Manager", "Sarvam AI platform") is False


def test_matcher_uses_industry_custom_keywords_and_allows_missing_salary():
    profile = {
        "skills": ["Python", "FastAPI", "SQL", "Docker"],
        "projects": [{"name": "AI Job Copilot", "tech_stack": ["Python", "FastAPI"], "description": "Built FastAPI backend"}],
        "education": [{"degree": "B.Tech Computer Science"}],
        "experience": [],
    }
    prefs = {
        "target_roles": ["Python Developer", "Backend Developer"],
        "preferred_locations": ["Bangalore", "Remote India"],
        "preferred_industries": ["Finance & FinTech"],
        "additional_requirements": "FastAPI, microservices",
        "experience_level": "entry",
        "work_modes": ["Remote", "Hybrid"],
    }
    job = {
        "title": "Junior Python Backend Developer",
        "company": "Stripe India",
        "location": "Bengaluru, India",
        "work_mode": "Onsite",
        "salary": "",
        "experience_required": "",
        "posted_date": "2026-12-18",
        "source": "Greenhouse Career Page",
        "application_url": "https://boards.greenhouse.io/stripe/jobs/123",
        "required_skills": ["Python", "FastAPI", "SQL"],
        "description": "FinTech payments platform hiring Python and FastAPI microservices developers in Bengaluru.",
    }
    scored = jm.deterministic_match(job, profile, prefs)
    assert scored["match_score"] >= 70
    assert scored["match_breakdown"]["score_calculated"] is True
    assert "Finance & FinTech" in scored["match_breakdown"]["matched_industries"]
    assert any("Custom keywords matched" in w for w in scored["match_breakdown"]["why_matches"])


def test_production_config_guards():
    prev_env, prev_jwt, prev_f = app_settings.APP_ENV, app_settings.JWT_SECRET, app_settings.FRONTEND_URL
    try:
        app_settings.APP_ENV = "production"
        app_settings.JWT_SECRET = "careerpilot-dev-secret-change-in-production"
        with pytest.raises(RuntimeError):
            app_settings.assert_production_ready()
        app_settings.FRONTEND_URL = "https://app.example.com,http://localhost:3000"
        assert app_settings.primary_frontend_url == "https://app.example.com"
        assert "http://localhost:3000" in app_settings.cors_origins
    finally:
        app_settings.APP_ENV, app_settings.JWT_SECRET, app_settings.FRONTEND_URL = prev_env, prev_jwt, prev_f


def test_resume_parser_txt_hash_inferred_roles_and_extraction_metadata():
    from app.services.resume_parser import (
        compute_extraction_metadata,
        compute_resume_content_hash,
        extract_txt_text_and_layout,
        heuristic_parse_resume,
        infer_roles_from_resume,
    )

    sample = (
        "Aman Gupta\n"
        "Bengaluru, India | aman@example.com\n"
        "SKILLS\nPython, FastAPI, SQL, Docker, Machine Learning, PyTorch\n"
        "PROJECTS\nRAG Copilot - Built with Python, FastAPI, LangChain\n"
        "EDUCATION\nB.Tech Computer Science, 2025\n"
    ).encode("utf-8")

    text, layout = extract_txt_text_and_layout(sample)
    assert "FastAPI" in text
    assert layout.get("source_format") == "txt"
    h1 = compute_resume_content_hash(sample)
    h2 = compute_resume_content_hash(sample)
    assert len(h1) == 64 and h1 == h2

    parsed = heuristic_parse_resume(text)
    roles = infer_roles_from_resume(parsed)
    assert any("Python" in r or "AI" in r or "Backend" in r for r in roles)

    meta_ok = compute_extraction_metadata(text, parsed)
    assert meta_ok["extraction_status"] in ("succeeded", "partial")
    assert meta_ok["extracted_at"]

    meta_fail = compute_extraction_metadata("", {}, error="Unreadable scanned PDF")
    assert meta_fail["extraction_status"] == "failed"
    assert "Unreadable" in meta_fail["extraction_error"]


def test_match_categories_decoupled_from_freshness_and_hr_company_signals():
    # Match category must NOT drop just because a listing is older
    cat_fresh, _ = jm._categorize_priority(82, eligible=True, is_expired=False, freshness_bucket="Posted within the last 24 hours")
    cat_older, _ = jm._categorize_priority(82, eligible=True, is_expired=False, freshness_bucket="Posted within the last 30 days")
    assert cat_fresh == cat_older == "Strong Match"
    assert jm._categorize_score(90) == "Excellent Match"
    assert jm._categorize_score(75) == "Strong Match"
    assert jm._categorize_score(60) == "Good Match"
    assert jm._categorize_score(45) == "Partial Match"
    assert jm._categorize_score(25) == "Low Relevance"

    # Unrelated accounting/finance roles must NOT match Python/Data/AI queries
    assert jh._matches_query_terms("Data Analyst, Python Developer", "Accounts Payable Analyst", "SQL Excel invoices") is False
    assert jh._matches_query_terms("Data Analyst, AI/ML Engineer", "Corporate Accounting Analyst", "GL reconciliation") is False
    assert jh.check_role_eligibility("Accounts Payable Analyst", "Invoice processing", ["Data Analyst", "Python Developer"])[0] is False
    assert jh.check_role_eligibility("Corporate Accounting Analyst", "Month-end close", ["AI/ML Engineer"])[0] is False

    # Misleading senior titles (SDE III, Staff Engineer, L5) must NOT be fresher-eligible
    sde3 = jh.analyze_experience_eligibility("SDE III - Backend", "Build scalable services in Python.", "")
    assert sde3["freshers_eligible"] is False
    assert sde3["min_years_required"] >= 3.0
    staff = jh.analyze_experience_eligibility("Staff Software Engineer", "Distributed systems", "")
    assert staff["freshers_eligible"] is False
    sde1 = jh.analyze_experience_eligibility("SDE I - Python (Fresher)", "Freshers welcome 0-1 years.", "")
    assert sde1["freshers_eligible"] is True

    # Stale 'running' search run reconciles cleanly to retryable 'failed'
    from app.agents.orchestrator import _reconcile_stale_search_run
    stale_run = {
        "type": "search_run",
        "run_id": "stale-test-id",
        "status": "running",
        "updated_at": "2025-01-01T00:00:00+00:00",
        "stages": [{"key": "discover", "label": "Searching", "status": "running", "detail": ""}],
    }
    rec = _reconcile_stale_search_run("nonexistent-user", stale_run, max_age_seconds=60)
    assert rec["status"] == "failed"
    assert "interrupted" in rec["error"].lower()

    # Verified active-hiring signals derive strictly from real discovered job records
    from app.agents.hr_radar import _build_company_hiring_signals
    signals = _build_company_hiring_signals([
        {
            "title": "Junior Python Engineer",
            "company": "Razorpay",
            "location": "Bengaluru, India",
            "required_skills": ["Python", "FastAPI", "SQL"],
            "application_url": "https://boards.greenhouse.io/razorpay/jobs/1",
            "source": "Greenhouse Career Page",
            "match_score": 81,
        }
    ])
    assert len(signals) == 1
    assert signals[0]["company"] == "Razorpay"
    assert signals[0]["source_name"] == "Verified Active Hiring"
    assert "boards.greenhouse.io/razorpay/jobs/1" in signals[0]["post_url"]


def test_phase1_command_parsing_latest_more_and_exclude_companies():
    p_latest = _heuristic_parse_command("Find the latest 50 fresher jobs")
    assert p_latest["intent"] == "find_jobs"
    assert p_latest["params"]["count"] == 50
    assert p_latest["params"]["experience_level"] == "fresher"
    assert p_latest["params"]["posted_within_days"] is None
    assert p_latest["params"]["role"] == ""

    p_more_da = _heuristic_parse_command("Find 20 more Data Analyst jobs in Pune")
    assert p_more_da["intent"] == "find_jobs"
    assert p_more_da["params"]["count"] == 20
    assert p_more_da["params"]["role"] == "Data Analyst"
    assert p_more_da["params"]["location"] == "Pune"
    assert p_more_da["params"]["posted_within_days"] is None

    p_excl_plain = _heuristic_parse_command("Exclude companies already shown and find 20 more jobs")
    assert p_excl_plain["intent"] == "find_jobs"
    assert p_excl_plain["params"]["exclude_shown_companies"] is True
    assert p_excl_plain["params"]["role"] == ""

    p_excl_rich = _heuristic_parse_command(
        "Exclude companies already shown and find 20 more Python Developer jobs in Bangalore, Remote India. "
        "Work mode: Remote, Hybrid; target industries: Finance & FinTech"
    )
    assert p_excl_rich["intent"] == "find_jobs"
    assert p_excl_rich["params"]["exclude_shown_companies"] is True
    assert p_excl_rich["params"]["role"] == "Python Developer"
    assert "Bangalore" in p_excl_rich["params"]["location"]
    assert p_excl_rich["params"]["work_mode"] == ""
    assert p_excl_rich["params"]["work_modes"] == ["remote", "hybrid"]
    assert "Finance & FinTech" in p_excl_rich["params"]["industries"]

    p_7d = _heuristic_parse_command("Find jobs posted in the last 7 days")
    assert p_7d["intent"] == "find_jobs"
    assert p_7d["params"]["posted_within_days"] == 7
    assert p_7d["params"]["location"] == ""

    p_24h = _heuristic_parse_command("Find Data Analyst jobs posted in last 24 hours in Pune")
    assert p_24h["intent"] == "find_jobs"
    assert p_24h["params"]["posted_within_days"] == 1
    assert p_24h["params"]["role"] == "Data Analyst"
    assert p_24h["params"]["location"] == "Pune"


def test_phase1_non_python_roles_when_target_roles_empty():
    profile_da = {
        "skills": ["SQL", "Tableau", "Power BI", "Pandas"],
        "projects": [{"name": "Retail Sales Dashboard", "tech_stack": ["SQL", "Power BI"], "description": "Built KPI dashboard"}],
        "education": [{"degree": "B.Sc Statistics"}],
        "experience": [],
    }
    prefs_empty = {
        "target_roles": [],
        "preferred_locations": ["Pune", "India"],
        "experience_level": "entry",
    }
    da_job = {
        "title": "Junior Data Analyst",
        "company": "FinServe Pune",
        "location": "Pune, India",
        "work_mode": "Onsite",
        "posted_date": "2026-12-18",
        "source": "Greenhouse Career Page",
        "application_url": "https://boards.greenhouse.io/finserve/jobs/1",
        "required_skills": ["SQL", "Power BI", "Tableau"],
        "description": "Entry level Data Analyst role in Pune using SQL, Power BI, and Tableau for KPI reporting.",
    }
    scored_da = jm.deterministic_match(da_job, profile_da, prefs_empty)
    assert scored_da["match_breakdown"]["role_mismatch_failed"] is False
    assert scored_da["match_score"] >= 55

    profile_android = {
        "skills": ["Kotlin", "Android", "Jetpack Compose", "REST API"],
        "projects": [{"name": "Campus Companion App", "tech_stack": ["Kotlin", "Android"], "description": "Published Android app"}],
        "education": [{"degree": "B.Tech IT"}],
        "experience": [],
    }
    android_job = {
        "title": "Junior Android Developer",
        "company": "AppCraft India",
        "location": "Bengaluru, India",
        "work_mode": "Hybrid",
        "posted_date": "2026-12-18",
        "source": "Ashby Career Page",
        "application_url": "https://jobs.ashbyhq.com/appcraft/2",
        "required_skills": ["Kotlin", "Android"],
        "description": "Fresher Android Developer building Jetpack Compose mobile apps with Kotlin.",
    }
    scored_android = jm.deterministic_match(android_job, profile_android, prefs_empty)
    assert scored_android["match_breakdown"]["role_mismatch_failed"] is False
    assert scored_android["match_score"] >= 55

    # Purely non-technical roles must still be filtered when target_roles is empty
    sales_job = {
        "title": "Inside Sales Executive",
        "company": "BizCorp",
        "location": "Pune, India",
        "description": "Outbound B2B cold calling and lead generation.",
    }
    scored_sales = jm.deterministic_match(sales_job, profile_da, prefs_empty)
    assert scored_sales["match_breakdown"]["role_mismatch_failed"] is True
    assert scored_sales["match_score"] <= 22


def test_phase1_step1_timeout_is_bounded_and_falls_back_cleanly():
    from unittest.mock import AsyncMock

    real_wait_for = asyncio.wait_for

    async def _hanging_boards(*_a, **_kw):
        await asyncio.sleep(5.0)
        return [], []

    async def _fast_wait_for(coro, timeout=None):
        # Simulate short timeout on Step 1 without slowing test suite
        return await real_wait_for(coro, timeout=0.05 if timeout and timeout >= 15 else timeout)

    async def _fake_remote(*_a, **_kw):
        return [
            {
                "title": "Junior Data Analyst",
                "company": "RemoteGlobal",
                "location": "Remote - India",
                "work_mode": "Remote",
                "posted_date": "2026-12-18",
                "source": "Remotive",
                "application_url": "https://remotive.com/jobs/123",
                "description": "Remote India friendly Data Analyst opening in SQL.",
                "employment_type": "Full-time",
            }
        ], [{"source": "Remotive", "status": "connected", "count": 1}]

    with (
        patch("app.agents.job_hunter.db.select_one", return_value=None),
        patch("app.agents.job_hunter.db.select_all", return_value=[]),
        patch("app.agents.job_hunter.db.get_conversation", return_value=None),
        patch("app.agents.job_hunter.db.upsert", side_effect=lambda table, row, conflict_cols=None: {**row, "id": row.get("id") or "mock-id"}),
        patch("app.agents.job_hunter._gather_primary_india_boards", side_effect=_hanging_boards),
        patch("app.agents.job_hunter._gather_remote_india_fallback", side_effect=_fake_remote),
        patch("app.agents.job_hunter._fetch_linkedin_guest", new=AsyncMock(return_value=([], {"source": "LinkedIn Jobs", "status": "no_results", "count": 0}))),
        patch("app.agents.job_hunter._check_respectful_platform", new=AsyncMock(return_value={"source": "Naukri.com", "status": "protected", "count": 0})),
        patch("app.agents.job_hunter.asyncio.wait_for", side_effect=_fast_wait_for),
    ):
        res = asyncio.run(jh.run_job_hunter(user_id="u-test", role="Data Analyst", location="Remote India", limit=10))
    assert res["total_found"] == 1
    assert any(st.get("source") == "Primary India Boards" for st in res["source_statuses"])
