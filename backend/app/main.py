import asyncio
from contextlib import asynccontextmanager
import os
import secrets
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import quote
import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .config import settings
from .database import db, merge_effective_preferences, pack_preferences_metadata, unpack_preferences, utc_now
from .models import (
    AnalyzeReplyRequest,
    AuthRequest,
    BatchAnalyzeRequest,
    BulkSelectRequest,
    CommandRequest,
    ContactApprovalRequest,
    ContactEmailUpdateRequest,
    ConversationCreateRequest,
    ConversationUpdateRequest,
    CustomizeResumeRequest,
    DisconnectProviderRequest,
    HrRadarAnalyzeRequest,
    HrRadarApprovalRequest,
    HrRadarDiscoverRequest,
    IngestEmailAlertRequest,
    IngestGmailAlertsRequest,
    InterviewPrepRequest,
    JobPreferencesUpdate,
    JobSearchRequest,
    JobStatusUpdateRequest,
    LinkedInConfigRequest,
    SavedSearchUrlsRequest,
    MockInterviewAnswerRequest,
    MockInterviewStartRequest,
    MonitorProfileUpsertRequest,
    NotificationPrefsUpdateRequest,
    OutreachGenerateRequest,
    OutreachUpdateRequest,
    PrepareApplicationsRequest,
    ProfileUpdate,
    RefreshTokenRequest,
    ResendVerificationRequest,
    ResearchCompaniesRequest,
    ResumeUpdateRequest,
    ScoringWeightsRequest,
    SettingsUpdateRequest,
    VerifyEmailRequest,
)
from .services.auth_service import (
    AuthFlowError,
    get_current_user,
    login_user,
    refresh_user_session,
    register_user,
    resend_verification_email,
    verify_email_callback,
)
from .services.llm_service import llm_service
from .services.resume_parser import (
    compute_extraction_metadata,
    compute_resume_content_hash,
    extract_docx_text_and_layout,
    extract_pdf_text_and_layout,
    extract_txt_text_and_layout,
    infer_roles_from_resume,
    parse_resume_with_ai,
)
from .services.gmail_service import (
    create_gmail_draft,
    disconnect_gmail,
    get_gmail_auth_url,
    handle_gmail_callback,
    list_gmail_labels,
    send_gmail_message,
    test_gmail_connection,
)
from .services.linkedin_service import (
    LINKEDIN_CFG_TAG,
    disconnect_linkedin,
    get_linkedin_auth_url,
    get_linkedin_connectivity_status,
    handle_linkedin_callback,
    save_linkedin_app_creds,
    save_saved_search_urls,
    test_linkedin_connection,
)
from .agents.orchestrator import (
    analyze_profile_and_resume,
    determine_application_route,
    handle_careerpilot_command,
    _log_activity,
    _finish_activity,
)
from .agents.job_hunter import check_all_job_sources, run_job_hunter
from .agents.job_matcher import (
    WEIGHTS_QUERY_TAG,
    compute_batch_summary,
    evaluate_role_readiness,
    get_scoring_weights,
    save_scoring_weights,
    score_jobs_for_user,
)
from .agents.company_researcher import research_company_and_contacts
from .agents.resume_customizer import (
    _build_docx_from_structured,
    _build_pdf_from_structured,
    customize_resume_for_job,
)
from .agents.outreach_agent import (
    analyze_hr_reply,
    build_followup_schedule,
    generate_outreach_drafts,
    recommend_job_outreach_strategy,
)
from .agents.hr_radar import (
    HR_RADAR_QUERY_TAG,
    analyze_hr_post,
    discover_hr_posts,
    list_hr_radar_posts,
    update_hr_post_approval,
)
from .agents.interview_coach import (
    evaluate_mock_answer,
    generate_interview_prep_kit,
    start_mock_interview,
)
from .agents.application_prep import _build_verified_form_data, generate_application_package
from .agents.job_alert_agent import ingest_gmail_job_alerts, ingest_raw_alert_email
from .agents.job_monitor import (
    MONITOR_QUERY_TAG,
    NOTIF_PREF_QUERY_TAG,
    delete_monitor_profile,
    dispatch_job_notifications,
    get_notification_prefs,
    list_monitor_profiles,
    monitor_scheduler_loop,
    run_due_monitors_once,
    run_monitor_cycle,
    save_notification_prefs,
    upsert_monitor_profile,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.assert_production_ready()
    stop_event = asyncio.Event()
    task = asyncio.create_task(monitor_scheduler_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="CareerPilot AI API",
    version="1.0.0",
    description="Multi-agent personal job hunting, resume customization, referral outreach, and interview preparation platform.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.CORS_ORIGIN_REGEX or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=600,
)


def _cors_headers_for_request(request: Request) -> Dict[str, str]:
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if settings.is_allowed_origin(origin):
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Vary": "Origin",
        }
    return {}


@app.exception_handler(AuthFlowError)
async def auth_flow_exception_handler(request: Request, exc: AuthFlowError):
    headers = _cors_headers_for_request(request)
    if exc.retry_after_seconds > 0:
        headers["Retry-After"] = str(exc.retry_after_seconds)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "code": exc.code,
            "retry_after_seconds": exc.retry_after_seconds,
        },
        headers=headers,
    )


@app.exception_handler(Exception)
async def global_cors_exception_handler(request: Request, exc: Exception):
    """Ensure unhandled exceptions still return JSON with proper CORS headers instead of masking errors as CORS failures."""
    return JSONResponse(
        status_code=500,
        content={"detail": f"Backend request failed ({type(exc).__name__}). Please retry."},
        headers=_cors_headers_for_request(request),
    )


def _mask_secret(val: str) -> str:
    if not val:
        return ""
    if len(val) <= 8:
        return "****"
    return f"{val[:4]}...{val[-4:]}"


async def _run_db(fn, *args, **kwargs):
    if db.active_mode == "supabase":
        return await asyncio.to_thread(fn, *args, **kwargs)
    return fn(*args, **kwargs)


# ======================== HEALTH ========================
@app.get("/api/health")
async def health_check() -> Dict[str, Any]:
    db_mode = db.active_mode
    db_connected = False
    db_status_label = "Database connection failed"

    if db_mode == "supabase":
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                r = await client.get(
                    f"{settings.SUPABASE_URL}/rest/v1/profiles?select=id&limit=1",
                    headers={
                        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                    },
                )
            if r.status_code in (200, 206):
                db_connected = True
                db_status_label = "Connected · Supabase"
            else:
                db_mode = "database_connection_failed"
                db_status_label = "Database connection failed"
        except Exception:
            db_mode = "database_connection_failed"
            db_status_label = "Database connection failed"
    elif db_mode == "local_sqlite":
        try:
            with db._conn() as conn:
                conn.execute("SELECT 1")
            db_connected = True
            db_status_label = "Connected · Local SQLite"
        except Exception:
            db_mode = "database_connection_failed"
            db_status_label = "Database connection failed"
    else:
        db_status_label = "Database connection failed"

    return {
        "status": "ok" if db_connected else "degraded",
        "service": "CareerPilot AI Backend",
        "app_env": settings.APP_ENV,
        "database_mode": db_mode,
        "database_connected": db_connected,
        "database_status_label": db_status_label,
        "supabase_configured": settings.supabase_configured,
        "jwt_configured": settings.jwt_configured,
        "cron_secret_configured": bool(settings.CRON_SECRET),
        "frontend_url_configured": bool(settings.cors_origins),
        "timestamp": utc_now(),
    }


# ======================== AUTH ========================
@app.post("/api/auth/register")
async def auth_register(body: AuthRequest) -> Dict[str, Any]:
    return await register_user(body.email, body.password, body.full_name or "")


@app.post("/api/auth/resend")
async def auth_resend(body: ResendVerificationRequest) -> Dict[str, Any]:
    return await resend_verification_email(body.email)


@app.post("/api/auth/verify")
async def auth_verify(body: VerifyEmailRequest) -> Dict[str, Any]:
    return await verify_email_callback(
        token_hash=body.token_hash,
        verify_type=body.type or "signup",
        code=body.code,
        access_token=body.access_token,
        refresh_token=body.refresh_token,
    )


@app.post("/api/auth/login")
async def auth_login(body: AuthRequest) -> Dict[str, Any]:
    return await login_user(body.email, body.password)


@app.post("/api/auth/refresh")
async def auth_refresh(body: RefreshTokenRequest) -> Dict[str, Any]:
    return await refresh_user_session(body.refresh_token)


@app.get("/api/auth/me")
async def auth_me(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    profile = await _run_db(db.select_one, "profiles", id=user["id"]) or {}
    return {"user": user, "profile": profile}


# ======================== DASHBOARD OVERVIEW ========================
@app.get("/api/dashboard")
async def get_dashboard(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    jobs = db.select_all("jobs", user_id=uid, order_by="match_score")
    companies = db.select_all("companies", user_id=uid, order_by="researched_at")
    contacts = db.select_all("referral_contacts", user_id=uid, order_by="created_at")
    resumes = db.select_all("resumes", user_id=uid, order_by="created_at")
    outreach = db.select_all("outreach_messages", user_id=uid, order_by="created_at")
    activities = db.select_all("agent_activities", user_id=uid, order_by="started_at")
    notifications = db.select_all("notifications", user_id=uid, order_by="created_at")
    profile = db.select_one("profiles", id=uid) or {}
    prefs = db.select_one("job_preferences", user_id=uid) or {}

    metrics = {
        "total_jobs_found": len(jobs),
        "excellent_matches": sum(1 for j in jobs if j.get("match_score", 0) >= 80),
        "shortlisted_jobs": sum(1 for j in jobs if j.get("selected")),
        "companies_researched": len(companies),
        "referral_contacts_discovered": len(contacts),
        "customized_resumes_generated": sum(1 for r in resumes if not r.get("is_original")),
        "messages_drafted": len(outreach),
        "applications_submitted": sum(1 for j in jobs if j.get("application_status") in ("Applied", "Assessment", "Interview", "Offer")),
        "interviews_scheduled": sum(1 for j in jobs if j.get("application_status") == "Interview"),
    }
    return {
        "metrics": metrics,
        "profile": profile,
        "preferences": prefs,
        "recent_jobs": jobs[:6],
        "recent_activities": activities[:10],
        "unread_notifications": sum(1 for n in notifications if not n.get("read")),
        "notifications": notifications[:10],
    }


def _unpack_preferences(prefs: Dict[str, Any]) -> Dict[str, Any]:
    return unpack_preferences(prefs)


def compute_user_workflow(uid: str) -> Dict[str, Any]:
    resumes = db.select_all("resumes", user_id=uid, order_by="created_at")
    prefs = db.select_one("job_preferences", user_id=uid) or {}
    profile = db.select_one("profiles", id=uid) or {}
    jobs = db.select_all("jobs", user_id=uid)
    companies = db.select_all("companies", user_id=uid)
    contacts = db.select_all("referral_contacts", user_id=uid)
    outreach = db.select_all("outreach_messages", user_id=uid)
    interviews = db.select_all("interview_sessions", user_id=uid)

    orig_resumes = [r for r in resumes if r.get("is_original")]
    latest_orig = orig_resumes[0] if orig_resumes else None
    cust_resumes = [r for r in resumes if not r.get("is_original")]
    approved_resumes = [r for r in cust_resumes if r.get("status") == "approved"]
    shortlisted_jobs = [j for j in jobs if j.get("selected")]
    approved_contacts = [c for c in contacts if c.get("approval_status") == "approved"]
    applied_jobs = [j for j in jobs if j.get("application_status") in ("Applied", "Assessment", "Interview", "Offer")]

    # Storage & DB verification for latest original resume
    orig_meta = (latest_orig.get("structured_data") or {}).get("_file_meta", {}) if latest_orig else {}
    has_resume = bool(latest_orig and latest_orig.get("id"))
    storage_verified = bool(orig_meta.get("storage_verified", True)) if has_resume else False
    has_prefs = bool((prefs.get("target_roles") or []) or (prefs.get("skills") or []))
    has_analysis = bool(
        latest_orig
        and (
            latest_orig.get("status") == "analyzed"
            or (latest_orig.get("structured_data") or {}).get("_analysis")
        )
    )

    if not has_resume:
        resume_status = "No resume uploaded"
    elif has_analysis:
        resume_status = "Analysis completed"
    else:
        resume_status = "Uploaded"

    raw_steps = [
        {
            "step_number": 1,
            "id": "upload_resume",
            "title": "Upload Resume",
            "route": "/",
            "done": has_resume and storage_verified,
            "summary": f"{latest_orig['file_name']} verified" if latest_orig else "Attach your PDF or DOCX resume",
            "output_count": len(orig_resumes),
        },
        {
            "step_number": 2,
            "id": "job_preferences",
            "title": "Set Job Preferences",
            "route": "/",
            "done": has_prefs,
            "summary": f"{len(prefs.get('target_roles') or [])} target role(s) saved" if has_prefs else "Select roles, locations & work mode",
            "output_count": len(prefs.get("target_roles") or []),
        },
        {
            "step_number": 3,
            "id": "analyze_profile",
            "title": "Analyze Profile",
            "route": "/profile-analysis",
            "done": has_analysis,
            "summary": f"{len(profile.get('skills') or [])} verified skills analyzed" if has_analysis else "Run Resume Analysis Agent",
            "output_count": len(profile.get("skills") or []),
        },
        {
            "step_number": 4,
            "id": "find_jobs",
            "title": "Find Jobs",
            "route": "/",
            "done": len(jobs) > 0,
            "summary": f"{len(jobs)} jobs discovered & scored" if jobs else "Chat with CareerPilot to search jobs",
            "output_count": len(jobs),
        },
        {
            "step_number": 5,
            "id": "shortlist",
            "title": "Review & Shortlist",
            "route": "/shortlist",
            "done": len(shortlisted_jobs) > 0,
            "summary": f"{len(shortlisted_jobs)} job(s) shortlisted" if shortlisted_jobs else "Select jobs you want to target",
            "output_count": len(shortlisted_jobs),
        },
        {
            "step_number": 6,
            "id": "company_research",
            "title": "Research Companies & Referrals",
            "route": "/companies",
            "done": len(companies) > 0 and len(approved_contacts) > 0,
            "summary": f"{len(companies)} companies, {len(approved_contacts)} approved contacts" if companies else "Research companies & approve contacts",
            "output_count": len(companies),
        },
        {
            "step_number": 7,
            "id": "customize_resume",
            "title": "Customize Resume",
            "route": "/customized-resumes",
            "done": len(approved_resumes) > 0 or len(cust_resumes) > 0,
            "summary": f"{len(cust_resumes)} tailored resume(s) ({len(approved_resumes)} approved)" if cust_resumes else "Generate tailored PDF & DOCX",
            "output_count": len(cust_resumes),
        },
        {
            "step_number": 8,
            "id": "outreach",
            "title": "Generate Outreach",
            "route": "/outreach",
            "done": len(outreach) > 0,
            "summary": f"{len(outreach)} outreach draft(s) ready" if outreach else "Draft referral emails & LinkedIn notes",
            "output_count": len(outreach),
        },
        {
            "step_number": 9,
            "id": "interview_prep",
            "title": "Interview Preparation",
            "route": "/interview",
            "done": len(interviews) > 0,
            "summary": f"{len(interviews)} prep/mock session(s)" if interviews else "Practice role & technical interviews",
            "output_count": len(interviews),
        },
        {
            "step_number": 10,
            "id": "application_tracking",
            "title": "Application Tracking",
            "route": "/tracker",
            "done": len(applied_jobs) > 0,
            "summary": f"{len(applied_jobs)} application(s) confirmed" if applied_jobs else "Confirm applications & track stages",
            "output_count": len(applied_jobs),
        },
    ]

    first_pending_found = False
    steps_out = []
    current_step = raw_steps[-1]
    for st in raw_steps:
        if st["done"]:
            status = "completed"
        elif not first_pending_found:
            status = "current"
            first_pending_found = True
            current_step = st
        else:
            status = "pending"
        steps_out.append({**st, "status": status})

    completed_count = sum(1 for s in steps_out if s["status"] == "completed")
    progress_percent = round((completed_count / len(steps_out)) * 100)

    # Exact Section 13 Next Recommended Action guidance
    if not (has_resume and storage_verified):
        next_action = {
            "message": "Start by attaching your PDF or DOCX resume in CareerPilot Chat.",
            "cta": "Upload Resume",
            "route": "/",
        }
    elif not has_prefs:
        next_action = {
            "message": "Your resume is ready. Tell CareerPilot your job preferences.",
            "cta": "Set Job Preferences",
            "route": "/",
        }
    elif not has_analysis:
        next_action = {
            "message": "Your preferences are saved. Analyze your resume to continue.",
            "cta": "Analyze Profile",
            "route": "/profile-analysis",
        }
    elif len(jobs) == 0:
        next_action = {
            "message": "Your profile is ready. Ask CareerPilot to find matching jobs.",
            "cta": "Find Jobs in Chat",
            "route": "/",
        }
    elif len(shortlisted_jobs) == 0:
        next_action = {
            "message": f"{len(jobs)} jobs found. Review and shortlist the ones you like.",
            "cta": "Review & Shortlist",
            "route": "/",
        }
    elif len(companies) == 0 or len(approved_contacts) == 0:
        next_action = {
            "message": "Your selection is ready. Start company and referral research (and approve contacts).",
            "cta": "Research Companies & Contacts",
            "route": "/companies",
        }
    elif len(cust_resumes) == 0 or len(approved_resumes) == 0:
        next_action = {
            "message": "Your contacts are approved. Customize and approve resumes for these jobs.",
            "cta": "Customize Resumes",
            "route": "/customized-resumes",
        }
    elif len(outreach) == 0:
        next_action = {
            "message": "Your resumes are ready. Generate personalized outreach.",
            "cta": "Generate Outreach",
            "route": "/outreach",
        }
    elif len(interviews) == 0:
        next_action = {
            "message": "Your outreach drafts are ready. Prepare for interviews.",
            "cta": "Prepare for Interviews",
            "route": "/interview",
        }
    else:
        next_action = {
            "message": "Track your submitted applications and follow up on referrals.",
            "cta": "Open Application Tracker",
            "route": "/tracker",
        }

    latest_resume_safe = None
    if latest_orig:
        latest_resume_safe = {
            "id": latest_orig["id"],
            "file_name": latest_orig.get("file_name"),
            "file_type": latest_orig.get("file_type"),
            "file_size": orig_meta.get("file_size", 0),
            "storage_verified": storage_verified,
            "storage_provider": orig_meta.get("storage_provider", "supabase_storage" if settings.supabase_configured else "local_disk"),
            "status": latest_orig.get("status"),
            "created_at": latest_orig.get("created_at"),
            "analysis": (latest_orig.get("structured_data") or {}).get("_analysis"),
        }

    return {
        "workflow_id": f"wf-{uid[:8]}",
        "user_id": uid,
        "resume_status": resume_status,
        "latest_resume": latest_resume_safe,
        "steps": steps_out,
        "current_step": current_step,
        "completed_count": completed_count,
        "total_steps": len(steps_out),
        "progress_percent": progress_percent,
        "next_recommended_action": next_action,
    }


@app.get("/api/workflow")
async def get_workflow(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return compute_user_workflow(user["id"])


# ======================== PROFILE & PREFERENCES ========================
@app.get("/api/profile")
async def get_profile(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    profile = db.select_one("profiles", id=user["id"]) or {"id": user["id"], "email": user["email"]}
    prefs = _unpack_preferences(db.select_one("job_preferences", user_id=user["id"]) or {})
    return {"profile": profile, "preferences": prefs}


@app.put("/api/profile")
async def update_profile(body: ProfileUpdate, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    updates["id"] = user["id"]
    updates["email"] = updates.get("email") or user["email"]
    updates["updated_at"] = utc_now()
    saved = db.upsert("profiles", updates, conflict_cols=["id"])
    return {"profile": saved}


@app.put("/api/preferences")
async def update_preferences(body: JobPreferencesUpdate, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    raw_dump = body.model_dump()
    conv_id = raw_dump.pop("conversation_id", None)
    data = pack_preferences_metadata(raw_dump)
    data["user_id"] = user["id"]
    data["updated_at"] = utc_now()
    saved = unpack_preferences(db.upsert("job_preferences", data, conflict_cols=["user_id"]))
    if conv_id:
        db.update_conversation(
            user["id"],
            conv_id,
            {
                "preferences": saved,
                "workflow_state": {"preferences": saved},
            },
        )
    _log_activity(user["id"], "Workflow", "Saved job preferences", "completed", 100, f"Roles: {', '.join(data.get('target_roles') or [])}")
    try:
        from .agents.job_monitor import ensure_default_monitor_for_conversation
        ensure_default_monitor_for_conversation(user["id"], conv_id, prefs=saved)
    except Exception:
        pass
    return {"preferences": saved, "workflow": compute_user_workflow(user["id"])}


# ======================== RESUMES ========================
@app.post("/api/resumes/upload")
async def upload_resume(
    file: UploadFile = File(...),
    replace: bool = Query(False),
    conversation_id: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    uid = user["id"]
    fname = (file.filename or "resume.pdf").strip()
    ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
    if ext not in ("pdf", "docx", "txt"):
        raise HTTPException(status_code=400, detail="Only PDF, DOCX, and TXT files are supported.")

    content = await file.read()
    file_size = len(content)
    if file_size == 0 or file_size > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File must be between 1 byte and 10 MB.")

    if ext == "pdf" and not content.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Invalid PDF file.")
    if ext == "docx" and not content.startswith(b"PK"):
        raise HTTPException(status_code=400, detail="Invalid DOCX file.")

    content_hash = compute_resume_content_hash(content)
    aid = _log_activity(uid, "Resume Studio", f"Upload & parse resume: {fname}", "running", 30)
    try:
        existing = db.select_all("resumes", user_id=uid, filters={"is_original": True})
        cached_same = next(
            (r for r in existing if ((r.get("structured_data") or {}).get("_file_meta") or {}).get("content_hash") == content_hash),
            None,
        )
        if ext == "docx":
            text, layout_meta = extract_docx_text_and_layout(content)
        elif ext == "txt":
            text, layout_meta = extract_txt_text_and_layout(content)
        else:
            text, layout_meta = extract_pdf_text_and_layout(content)

        if not text.strip():
            raise HTTPException(status_code=400, detail="Could not extract readable text from this file. Please upload a text-based PDF, DOCX, or TXT file.")

        if cached_same and not replace:
            structured = dict(cached_same.get("structured_data") or {})
            reused_cache = True
        else:
            structured = await parse_resume_with_ai(uid, text)
            reused_cache = False
        structured["_layout"] = layout_meta
        inferred_roles = infer_roles_from_resume(structured)
        structured["inferred_roles"] = inferred_roles
        ext_meta = compute_extraction_metadata(text, structured)

        other_conv_resume_ids = {
            (c.get("resume_id") or ((c.get("workflow_state") or {}).get("resume_id") or ""))
            for c in db.list_conversations(uid)
            if c.get("id") != conversation_id
        }
        if replace and existing:
            remaining = []
            for old_r in existing:
                if old_r["id"] in other_conv_resume_ids:
                    remaining.append(old_r)
                    continue
                if old_r.get("original_storage_path"):
                    db.delete_file_bytes(old_r["original_storage_path"])
                db.delete_by_id("resumes", old_r["id"], uid)
            existing = remaining

        resume_id = str(uuid.uuid4())
        storage_path = db.save_file_bytes(uid, f"originals/{resume_id}.{ext}", content)
        storage_verified = db.verify_file_exists(storage_path)
        if not storage_verified:
            raise HTTPException(status_code=500, detail="File upload could not be verified in storage. Please retry.")

        storage_provider = "supabase_storage" if storage_path.startswith("sb://") else "local_disk"
        structured["_file_meta"] = {
            "file_size": file_size,
            "content_hash": content_hash,
            "reused_parse_cache": reused_cache,
            "storage_verified": storage_verified,
            "storage_provider": storage_provider,
            "uploaded_at": utc_now(),
            **ext_meta,
        }

        rec = db.upsert(
            "resumes",
            {
                "id": resume_id,
                "user_id": uid,
                "is_original": True,
                "version": len(existing) + 1,
                "title": f"Original Resume ({fname})",
                "file_name": fname,
                "file_type": ext,
                "original_storage_path": storage_path,
                "extracted_text": text[:30000],
                "structured_data": structured,
                "status": f"parsed_{ext_meta['extraction_status']}",
                "created_at": utc_now(),
                "updated_at": utc_now(),
            },
        )
        # Verify DB record exists
        verified_rec = db.select_one("resumes", id=resume_id, user_id=uid)
        if not verified_rec:
            raise HTTPException(status_code=500, detail="Resume database record could not be verified. Please retry.")

        # Sync extracted facts into user profile (do not retain stale skills/projects from replaced resumes)
        existing_prof = db.select_one("profiles", id=uid) or {}
        profile_payload = {
            "id": uid,
            "email": structured.get("email") or existing_prof.get("email") or user["email"],
            "full_name": structured.get("full_name") or existing_prof.get("full_name") or user.get("full_name", ""),
            "phone": structured.get("phone") if structured.get("phone") is not None else existing_prof.get("phone", ""),
            "location": structured.get("location") if structured.get("location") is not None else existing_prof.get("location", ""),
            "linkedin_url": structured.get("linkedin_url") or existing_prof.get("linkedin_url", ""),
            "github_url": structured.get("github_url") or existing_prof.get("github_url", ""),
            "portfolio_url": structured.get("portfolio_url") or existing_prof.get("portfolio_url", ""),
            "headline": structured.get("headline") or (inferred_roles[0] if inferred_roles else ""),
            "summary": structured.get("summary") or "",
            "skills": structured.get("skills") or [],
            "experience": structured.get("experience") or [],
            "education": structured.get("education") or [],
            "projects": structured.get("projects") or [],
            "certifications": structured.get("certifications") or [],
            "updated_at": utc_now(),
        }
        profile = db.upsert("profiles", profile_payload, conflict_cols=["id"])
        _finish_activity(
            aid,
            uid,
            "completed",
            f"Verified upload ({ext_meta['extraction_status']}) & extracted {len(profile.get('skills', []))} skills from {fname}.",
        )

        safe_rec = {
            **verified_rec,
            "original_storage_path": "",  # Never expose private bucket paths
            "file_size": file_size,
            "storage_verified": storage_verified,
            "storage_provider": storage_provider,
            "extraction_status": ext_meta["extraction_status"],
            "extracted_at": ext_meta["extracted_at"],
            "extraction_error": ext_meta["extraction_error"],
            "missing_sections": ext_meta["missing_sections"],
            "inferred_roles": inferred_roles,
            "storage_status": "Verified in Supabase Storage" if storage_provider == "supabase_storage" else "Verified in Local Storage",
        }
        if conversation_id:
            db.update_conversation(
                uid,
                conversation_id,
                {"resume_id": resume_id, "workflow_state": {"resume_id": resume_id}},
            )
        return {"resume": safe_rec, "profile": profile, "workflow": compute_user_workflow(uid)}
    except HTTPException:
        _finish_activity(aid, uid, "failed", "Resume upload validation failed.")
        raise
    except Exception as exc:
        _finish_activity(aid, uid, "failed", str(exc))
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/resumes/analyze")
async def analyze_resume_endpoint(
    conversation_id: Optional[str] = Query(None),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        out = await analyze_profile_and_resume(user["id"], conversation_id=conversation_id)
        if conversation_id and out.get("analysis"):
            db.update_conversation(user["id"], conversation_id, {"workflow_state": {"analysis": out["analysis"]}})
        return {**out, "workflow": compute_user_workflow(user["id"])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/resumes")
async def list_resumes(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    resumes = await _run_db(db.select_all, "resumes", user_id=user["id"], order_by="created_at")
    safe_list = []
    for r in resumes:
        meta = (r.get("structured_data") or {}).get("_file_meta") or {}
        has_extracted = bool((r.get("extracted_text") or r.get("parsed_text") or "").strip())
        safe_list.append({
            **r,
            "original_storage_path": "",
            "customized_docx_path": "",
            "customized_pdf_path": "",
            "file_size": meta.get("file_size", 0),
            "storage_verified": meta.get("storage_verified", True),
            "storage_provider": meta.get("storage_provider", "supabase_storage" if settings.supabase_configured else "local_disk"),
            "storage_status": "Verified in Supabase Storage" if meta.get("storage_provider") == "supabase_storage" else "Verified in Local Storage",
            "extraction_status": meta.get("extraction_status", "succeeded" if has_extracted else "failed"),
            "extracted_at": meta.get("extracted_at") or r.get("updated_at") or r.get("created_at") or "",
            "extraction_error": meta.get("extraction_error", ""),
            "missing_sections": meta.get("missing_sections", []),
            "inferred_roles": meta.get("inferred_roles", []),
            "content_hash": meta.get("content_hash", ""),
        })
    return {"resumes": safe_list}


@app.post("/api/resumes/customize")
async def customize_resumes(body: CustomizeResumeRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    all_jobs = db.select_all("jobs", user_id=uid)
    target_jobs = [j for j in all_jobs if body.job_ids and j["id"] in body.job_ids]
    if not target_jobs:
        target_jobs = [j for j in all_jobs if j.get("selected")]
    if not target_jobs:
        raise HTTPException(status_code=400, detail="Please select at least one job first.")

    eff_resume_id = body.resume_id
    if not eff_resume_id and body.conversation_id:
        conv = db.get_conversation(uid, body.conversation_id)
        eff_resume_id = (conv or {}).get("resume_id") or ((conv or {}).get("workflow_state") or {}).get("resume_id")
    base_resume = db.select_one("resumes", id=eff_resume_id, user_id=uid) if eff_resume_id else None
    aid = _log_activity(uid, "Resume Studio", f"Customize resume for {len(target_jobs)} job(s)", "running", 25)
    created = []
    for j in target_jobs[:8]:
        r = await customize_resume_for_job(uid, j, base_resume)
        created.append(r)
    if body.conversation_id and created:
        db.append_conv_state_ids(uid, body.conversation_id, "customized_resume_ids", [r["id"] for r in created])
    _finish_activity(aid, uid, "awaiting_approval", f"Generated {len(created)} customized resume version(s).")
    return {"resumes": created}


@app.put("/api/resumes/{resume_id}")
async def update_resume(resume_id: str, body: ResumeUpdateRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    res = await _run_db(db.select_one, "resumes", id=resume_id, user_id=uid)
    if not res:
        raise HTTPException(status_code=404, detail="Resume not found.")

    sd = dict(body.structured_data or res.get("structured_data") or {})
    if body.summary is not None:
        sd["summary"] = body.summary
    if body.skills is not None:
        sd["skills"] = body.skills
    # Preserve existing _file_meta when frontend sends edited structured_data
    existing_meta = dict((res.get("structured_data") or {}).get("_file_meta") or {})
    if existing_meta:
        merged_meta = dict(sd.get("_file_meta") or {})
        existing_meta.update(merged_meta)
        sd["_file_meta"] = existing_meta

    layout_meta = sd.get("_layout") or {}
    docx_bytes = _build_docx_from_structured(sd, layout_meta)
    pdf_bytes = _build_pdf_from_structured(sd, layout_meta)
    docx_path = await _run_db(db.save_file_bytes, uid, f"customized/{resume_id}_v{res['version']}.docx", docx_bytes)
    pdf_path = await _run_db(db.save_file_bytes, uid, f"customized/{resume_id}_v{res['version']}.pdf", pdf_bytes)

    updates = {
        "structured_data": sd,
        "customized_docx_path": docx_path,
        "customized_pdf_path": pdf_path,
        "status": body.status or res.get("status", "drafted"),
        "updated_at": utc_now(),
    }
    updated = await _run_db(db.update_by_id, "resumes", resume_id, uid, updates)

    # Sync edits to an original/master resume back into the user's profile
    if not res.get("job_id"):
        prof = await _run_db(db.select_one, "profiles", id=uid) or {}
        if prof:
            prof_updates: Dict[str, Any] = {"updated_at": utc_now()}
            for key in ("full_name", "phone", "location", "headline", "summary", "skills", "education", "experience", "projects", "certifications"):
                if key in sd and sd.get(key) is not None:
                    prof_updates[key] = sd.get(key)
            await _run_db(db.upsert, "profiles", {**prof, **prof_updates, "id": uid}, conflict_cols=["id"])
    return {"resume": updated}


@app.post("/api/resumes/{resume_id}/approve")
async def approve_resume(resume_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    updated = await _run_db(db.update_by_id, "resumes", resume_id, user["id"], {"status": "approved", "updated_at": utc_now()})
    if not updated:
        raise HTTPException(status_code=404, detail="Resume not found.")
    return {"resume": updated}


@app.get("/api/resumes/{resume_id}/download")
async def download_resume(
    resume_id: str,
    fmt: str = Query("pdf", pattern="^(pdf|docx)$"),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Response:
    res = await _run_db(db.select_one, "resumes", id=resume_id, user_id=user["id"])
    if not res:
        raise HTTPException(status_code=404, detail="Resume not found.")

    path = res.get("customized_pdf_path") if fmt == "pdf" else res.get("customized_docx_path")
    if not path and res.get("is_original") and res.get("file_type") == fmt:
        path = res.get("original_storage_path")

    content = await _run_db(db.read_file_bytes, path or "")
    if not content:
        # Rebuild cleanly from structured data if needed
        sd = res.get("structured_data") or {}
        content = _build_pdf_from_structured(sd) if fmt == "pdf" else _build_docx_from_structured(sd)

    media_type = (
        "application/pdf"
        if fmt == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    fname = f"{res.get('file_name', 'resume')}.{fmt}".replace('"', "")
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.delete("/api/resumes/{resume_id}")
async def delete_resume(resume_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    res = db.select_one("resumes", id=resume_id, user_id=user["id"])
    if not res:
        raise HTTPException(status_code=404, detail="Resume not found.")
    for path_key in ("original_storage_path", "customized_docx_path", "customized_pdf_path"):
        p = res.get(path_key)
        if p and (not path_key == "original_storage_path" or res.get("is_original")):
            db.delete_file_bytes(p)
    ok = db.delete_by_id("resumes", resume_id, user["id"])
    return {"deleted": ok}


# ======================== INDEPENDENT CONVERSATIONS & CHAT ========================
def _safe_resume_view(r: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not r:
        return None
    meta = (r.get("structured_data") or {}).get("_file_meta") or {}
    return {
        **r,
        "original_storage_path": "",
        "customized_docx_path": "",
        "customized_pdf_path": "",
        "file_size": meta.get("file_size", 0),
        "storage_verified": meta.get("storage_verified", True),
        "storage_provider": meta.get(
            "storage_provider",
            "supabase_storage" if settings.supabase_configured else "local_disk",
        ),
    }


async def _build_conversation_snapshot(
    uid: str,
    conv: Dict[str, Any],
    msg_limit: int = 50,
    msg_offset: int = 0,
    is_fresh: bool = False,
) -> Dict[str, Any]:
    cid = conv["id"]
    wf = {**db.default_workflow_state(), **(conv.get("workflow_state") or {})}

    # Fetch independent user tables concurrently via one event-loop AsyncClient so restoration stays sub-second without thread-pool contention
    if db.active_mode == "supabase":
        async with httpx.AsyncClient(timeout=15.0) as aclient:
            if is_fresh:
                resumes_all, searches, profile_row, user_settings_raw, account_prefs_row = await asyncio.gather(
                    db.aselect_all(aclient, "resumes", uid, None, "created_at", True),
                    db.aselect_all(aclient, "saved_searches", uid, None, "created_at", True),
                    db.aselect_one(aclient, "profiles", id=uid),
                    db.aget_user_settings_raw(aclient, uid),
                    db.aselect_one(aclient, "job_preferences", user_id=uid),
                )
                all_msgs, all_jobs, all_comps, all_contacts, all_outreach, all_ivs = [], [], [], [], [], []
            else:
                (
                    all_msgs,
                    resumes_all,
                    all_jobs,
                    all_comps,
                    all_contacts,
                    all_outreach,
                    all_ivs,
                    searches,
                    profile_row,
                    user_settings_raw,
                    account_prefs_row,
                ) = await asyncio.gather(
                    db.aselect_all(aclient, "chat_messages", uid, None, "created_at", False),
                    db.aselect_all(aclient, "resumes", uid, None, "created_at", True),
                    db.aselect_all(aclient, "jobs", uid, None, "match_score", True),
                    db.aselect_all(aclient, "companies", uid, None, "researched_at", True),
                    db.aselect_all(aclient, "referral_contacts", uid, None, "created_at", True),
                    db.aselect_all(aclient, "outreach_messages", uid, None, "created_at", True),
                    db.aselect_all(aclient, "interview_sessions", uid, None, "created_at", True),
                    db.aselect_all(aclient, "saved_searches", uid, None, "created_at", True),
                    db.aselect_one(aclient, "profiles", id=uid),
                    db.aget_user_settings_raw(aclient, uid),
                    db.aselect_one(aclient, "job_preferences", user_id=uid),
                )
        profile_row = profile_row or {}
        user_settings_raw = user_settings_raw or {}
    elif is_fresh:
        all_msgs, all_jobs, all_comps, all_contacts, all_outreach, all_ivs = [], [], [], [], [], []
        resumes_all = db.select_all("resumes", user_id=uid, order_by="created_at")
        searches = db.select_all("saved_searches", user_id=uid, order_by="created_at")
        profile_row = db.select_one("profiles", id=uid) or {}
        user_settings_raw = db.get_user_settings_raw(uid)
        account_prefs_row = db.select_one("job_preferences", user_id=uid) or {}
    else:
        all_msgs = db.select_all("chat_messages", user_id=uid, order_by="created_at", desc=False)
        resumes_all = db.select_all("resumes", user_id=uid, order_by="created_at")
        all_jobs = db.select_all("jobs", user_id=uid, order_by="match_score")
        all_comps = db.select_all("companies", user_id=uid, order_by="researched_at")
        all_contacts = db.select_all("referral_contacts", user_id=uid, order_by="created_at")
        all_outreach = db.select_all("outreach_messages", user_id=uid, order_by="created_at")
        all_ivs = db.select_all("interview_sessions", user_id=uid, order_by="created_at")
        searches = db.select_all("saved_searches", user_id=uid, order_by="created_at")
        profile_row = db.select_one("profiles", id=uid) or {}
        user_settings_raw = db.get_user_settings_raw(uid)
        account_prefs_row = db.select_one("job_preferences", user_id=uid) or {}

    conv_msgs_full = [m for m in all_msgs if isinstance(m.get("metadata"), dict) and m["metadata"].get("conversation_id") == cid]
    total_messages = len(conv_msgs_full)
    if msg_limit > 0 and total_messages > msg_limit + msg_offset:
        end_idx = total_messages - msg_offset
        start_idx = max(0, end_idx - msg_limit)
        conv_msgs = conv_msgs_full[start_idx:end_idx]
        has_more_messages = start_idx > 0
    else:
        end_idx = max(0, total_messages - msg_offset)
        conv_msgs = conv_msgs_full[:end_idx]
        has_more_messages = False

    resume_id = conv.get("resume_id") or wf.get("resume_id")
    conv_resume = next((r for r in resumes_all if r["id"] == resume_id), None)
    if not conv_resume and resume_id == "":
        conv_resume = None

    job_id_set = set(wf.get("job_ids") or [])
    short_set = set(wf.get("shortlisted_job_ids") or [])
    conv_jobs = []
    for j in all_jobs:
        if j["id"] in job_id_set:
            conv_jobs.append({**j, "selected": j["id"] in short_set})

    comp_id_set = set(wf.get("company_ids") or [])
    comp_names = {(j.get("company") or "").lower() for j in conv_jobs if j["id"] in short_set}
    conv_companies = [
        c for c in all_comps if c["id"] in comp_id_set or (c.get("name") or "").lower() in comp_names
    ]

    contact_id_set = set(wf.get("contact_ids") or [])
    conv_contacts = [
        c for c in all_contacts
        if c["id"] in contact_id_set or c.get("job_id") in short_set
    ]

    cust_id_set = set(wf.get("customized_resume_ids") or [])
    conv_cust_resumes = [
        _safe_resume_view(r)
        for r in resumes_all
        if not r.get("is_original") and (r["id"] in cust_id_set or r.get("job_id") in short_set)
    ]

    out_id_set = set(wf.get("outreach_ids") or [])
    jobs_map = {j["id"]: j for j in conv_jobs}
    contacts_map = {c["id"]: c for c in all_contacts}
    resumes_map = {r["id"]: r for r in resumes_all}
    conv_outreach = []
    for o in all_outreach:
        if o["id"] in out_id_set or o.get("job_id") in short_set:
            ro = resumes_map.get(o.get("resume_id") or "")
            conv_outreach.append({
                **o,
                "job": jobs_map.get(o.get("job_id") or ""),
                "contact": contacts_map.get(o.get("contact_id") or ""),
                "resume": _safe_resume_view(ro),
            })

    iv_id_set = set(wf.get("interview_ids") or [])
    conv_interviews = [
        iv for iv in all_ivs if iv["id"] in iv_id_set or iv.get("job_id") in job_id_set
    ]

    conv_searches = [
        s for s in searches
        if s.get("query") not in ("__CONV__", MONITOR_QUERY_TAG, NOTIF_PREF_QUERY_TAG, "__ALERT_SYNC__", HR_RADAR_QUERY_TAG, WEIGHTS_QUERY_TAG, LINKEDIN_CFG_TAG)
        and not str(s.get("query") or "").startswith("__SEARCH_RUN__:")
        and isinstance(s.get("filters"), dict)
        and s["filters"].get("conversation_id") == cid
    ]
    latest_search_run = next(
        (
            s.get("filters")
            for s in searches
            if str(s.get("query") or "").startswith("__SEARCH_RUN__:")
            and isinstance(s.get("filters"), dict)
            and s["filters"].get("type") == "search_run"
            and s["filters"].get("conversation_id") == cid
        ),
        None,
    )
    if latest_search_run:
        from .agents.orchestrator import _reconcile_stale_search_run
        latest_search_run = _reconcile_stale_search_run(uid, latest_search_run)
    monitors = list_monitor_profiles(uid, saved_rows=searches)
    conv_monitor = next((m for m in monitors if m.get("conversation_id") == cid), None)

    prefs = merge_effective_preferences(account_prefs_row, conv.get("preferences") or wf.get("preferences") or {})
    analysis = wf.get("analysis") or ((conv_resume or {}).get("structured_data") or {}).get("_analysis")

    # Enrich jobs with recommended Strategy A-E cleanly inside snapshot
    for j in conv_jobs:
        j_contacts = [c for c in conv_contacts if c.get("job_id") == j["id"] or (c.get("company") or "").lower() == (j.get("company") or "").lower()]
        j["strategy"] = recommend_job_outreach_strategy(j, j_contacts)

    hr_posts = list_hr_radar_posts(uid, cid, saved_rows=searches)
    batch_summary = compute_batch_summary(conv_jobs, conv_contacts, conv_cust_resumes)
    scoring_weights = get_scoring_weights(uid, saved_rows=searches)
    fallback_orig = conv_resume or next((r for r in resumes_all if r.get("is_original")), None)
    role_readiness = evaluate_role_readiness(
        uid,
        conv_resume["id"] if conv_resume else None,
        profile_data=profile_row,
        resume_data=fallback_orig,
    )
    li_status = get_linkedin_connectivity_status(uid, saved_rows=searches, user_settings=user_settings_raw)
    hiring_hr_posts = [p for p in hr_posts if p.get("category") in ("CONFIRMED_OPENING", "ACTIVE_HIRING", "FRESHER_HIRING", "REFERRAL_OPPORTUNITY")]
    relevant_hr_posts = [p for p in hr_posts if int(p.get("relevance_score") or 0) >= 45 and p.get("category") != "IRRELEVANT"]
    fresh_buckets = ("Posted within the last 24 hours", "Posted within the last 3 days", "Posted within the last 7 days")
    fresh_jobs_cnt = sum(
        1 for j in conv_jobs
        if ((j.get("match_breakdown") or {}).get("v2_meta") or {}).get("freshness_bucket") in fresh_buckets
    )
    fresh_hr_cnt = sum(
        1 for p in hr_posts
        if p.get("post_freshness") in fresh_buckets
    )
    linkedin_monitoring_summary = {
        "linkedin_connection_status": li_status.get("authentication_status", "Not configured"),
        "account_connected": li_status.get("account_connected", False),
        "monitoring_status": "Active" if (conv_monitor and conv_monitor.get("enabled", True)) else ("Configured" if conv_monitor else "Auto-ready"),
        "last_successful_sync": (conv_monitor or {}).get("last_successful_sync") or li_status.get("last_successful_sync") or "",
        "posts_discovered": len(hr_posts),
        "hiring_posts": len(hiring_hr_posts),
        "relevant_hr_posts": len(relevant_hr_posts),
        "fresh_opportunities": fresh_jobs_cnt + fresh_hr_cnt,
        "linkedin_connectivity": li_status,
    }

    return {
        "conversation": conv,
        "messages": conv_msgs,
        "total_messages": total_messages,
        "has_more_messages": has_more_messages,
        "resume": _safe_resume_view(conv_resume),
        "preferences": prefs,
        "analysis": analysis,
        "jobs": conv_jobs,
        "companies": conv_companies,
        "contacts": conv_contacts,
        "customized_resumes": conv_cust_resumes,
        "outreach": conv_outreach,
        "interviews": conv_interviews,
        "latest_source_statuses": conv_searches[0].get("source_status", []) if conv_searches else [],
        "latest_search_run": latest_search_run,
        "search_history": conv_searches[:10],
        "monitor": conv_monitor,
        "hr_radar_posts": hr_posts,
        "batch_summary": batch_summary,
        "scoring_weights": scoring_weights,
        "role_readiness": role_readiness,
        "linkedin_monitoring_summary": linkedin_monitoring_summary,
    }


@app.get("/api/conversations")
async def list_conversations_endpoint(
    q: str = "",
    limit: int = 20,
    offset: int = 0,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    safe_limit = max(1, min(100, int(limit or 20)))
    safe_offset = max(0, int(offset or 0))
    batch = db.list_conversations(user["id"], q=q, limit=safe_limit + 1, offset=safe_offset)
    has_more = len(batch) > safe_limit
    convs = batch[:safe_limit]
    return {"conversations": convs, "has_more": has_more, "limit": safe_limit, "offset": safe_offset}


@app.post("/api/conversations")
async def create_conversation_endpoint(
    body: ConversationCreateRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    conv = db.create_conversation(
        user["id"],
        title=body.title or "New Job Search",
        resume_id=body.resume_id or "",
    )
    return {"conversation": conv, "snapshot": await _build_conversation_snapshot(user["id"], conv, is_fresh=True)}


@app.get("/api/conversations/{conv_id}")
async def get_conversation_endpoint(
    conv_id: str,
    msg_limit: int = 50,
    msg_offset: int = 0,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    conv = db.get_conversation(user["id"], conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return await _build_conversation_snapshot(user["id"], conv, msg_limit=msg_limit, msg_offset=msg_offset)


@app.put("/api/conversations/{conv_id}")
async def update_conversation_endpoint(
    conv_id: str,
    body: ConversationUpdateRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if isinstance(updates.get("preferences"), dict):
        updates["preferences"] = {**updates["preferences"], "updated_at": updates["preferences"].get("updated_at") or utc_now()}
    updated = db.update_conversation(user["id"], conv_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return {"conversation": updated}


@app.delete("/api/conversations/{conv_id}")
async def delete_conversation_endpoint(
    conv_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    ok = db.delete_conversation(user["id"], conv_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return {"deleted": True}


@app.get("/api/chat/history")
async def chat_history(
    conversation_id: Optional[str] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    msgs = db.select_all("chat_messages", user_id=user["id"], order_by="created_at", desc=False)
    if conversation_id:
        msgs = [m for m in msgs if isinstance(m.get("metadata"), dict) and m["metadata"].get("conversation_id") == conversation_id]
    searches = db.select_all("saved_searches", user_id=user["id"], order_by="created_at")
    searches = [s for s in searches if s.get("query") not in ("__CONV__", MONITOR_QUERY_TAG, NOTIF_PREF_QUERY_TAG, "__ALERT_SYNC__", HR_RADAR_QUERY_TAG, WEIGHTS_QUERY_TAG, LINKEDIN_CFG_TAG)]
    return {"messages": msgs[-60:], "saved_searches": searches[:20]}


@app.delete("/api/chat/history")
async def clear_chat_history(
    conversation_id: Optional[str] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    msgs = db.select_all("chat_messages", user_id=user["id"])
    for m in msgs:
        if conversation_id:
            meta = m.get("metadata") or {}
            if isinstance(meta, dict) and meta.get("conversation_id") == conversation_id:
                db.delete_by_id("chat_messages", m["id"], user["id"])
        else:
            db.delete_by_id("chat_messages", m["id"], user["id"])
    return {"cleared": True}


@app.post("/api/chat")
async def chat_command(body: CommandRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if not body.command.strip():
        raise HTTPException(status_code=400, detail="Please enter a command or message.")
    return await handle_careerpilot_command(
        user["id"],
        body.command.strip(),
        body.context,
        conversation_id=body.conversation_id,
    )


# ======================== JOBS & MATCHING ========================
@app.post("/api/jobs/search")
async def search_jobs(body: JobSearchRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    excl_companies = []
    if body.exclude_shown_companies and body.conversation_id:
        c = db.get_conversation(uid, body.conversation_id)
        jids = set(((c or {}).get("workflow_state") or {}).get("job_ids") or [])
        excl_companies = [j.get("company", "") for j in db.select_all("jobs", user_id=uid) if j["id"] in jids]

    aid1 = _log_activity(uid, "Job Hunter", f"Search: {body.role or 'Preferences'}", "running", 25)
    res = await run_job_hunter(
        user_id=uid,
        role=body.role or "",
        roles=body.roles or None,
        skills=body.skills,
        location=body.location or "",
        experience_level=body.experience_level or "",
        work_mode=body.work_mode or "",
        work_modes=body.work_modes or None,
        employment_type=body.employment_type or "",
        employment_types=body.employment_types or None,
        industries=body.preferred_industries or None,
        limit=body.limit,
        conversation_id=body.conversation_id,
        exclude_companies=excl_companies,
        posted_within_days=body.posted_within_days,
    )
    _finish_activity(aid1, uid, "completed", f"Found {res['total_found']} unique live jobs.")

    aid2 = _log_activity(uid, "Job Matcher", "Score search results", "running", 60)
    scored = res["jobs"]
    resume_missing_notice = ""
    try:
        search_jids = [j["id"] for j in res["jobs"]]
        if search_jids:
            scored = await score_jobs_for_user(uid, search_jids, conversation_id=body.conversation_id)
            _finish_activity(aid2, uid, "completed", f"Scored {len(scored)} jobs.")
        else:
            _finish_activity(aid2, uid, "completed", "No jobs returned to score.")
    except ValueError as exc:
        resume_missing_notice = str(exc)
        _finish_activity(aid2, uid, "completed", f"Returned {len(scored)} preference-matched jobs (unscored until resume upload).")

    res["jobs"] = scored
    if resume_missing_notice:
        res["resume_missing_notice"] = resume_missing_notice
    return res


@app.post("/api/jobs/score")
async def rescore_jobs(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    scored = await score_jobs_for_user(user["id"])
    return {"jobs": scored}


@app.get("/api/jobs/sources-status")
async def get_job_sources_status(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    statuses = await check_all_job_sources()
    return {"sources": statuses}


@app.get("/api/jobs")
async def list_jobs(
    selected_only: bool = False,
    conversation_id: Optional[str] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    filters = {"selected": True} if selected_only else None
    jobs = db.select_all("jobs", user_id=user["id"], filters=filters, order_by="match_score")
    if conversation_id:
        conv = db.get_conversation(user["id"], conversation_id)
        wf = (conv or {}).get("workflow_state") or {}
        conv_jids = set(wf.get("job_ids") or [])
        short_set = set(wf.get("shortlisted_job_ids") or [])
        jobs = [
            {**j, "selected": j["id"] in short_set}
            for j in jobs
            if j["id"] in conv_jids and (not selected_only or j["id"] in short_set)
        ]
    searches = db.select_all("saved_searches", user_id=user["id"], order_by="created_at")
    searches = [s for s in searches if s.get("query") not in ("__CONV__", MONITOR_QUERY_TAG, NOTIF_PREF_QUERY_TAG, "__ALERT_SYNC__", HR_RADAR_QUERY_TAG, WEIGHTS_QUERY_TAG, LINKEDIN_CFG_TAG)]
    if conversation_id:
        searches = [s for s in searches if isinstance(s.get("filters"), dict) and s["filters"].get("conversation_id") == conversation_id]
    return {
        "jobs": jobs,
        "latest_source_statuses": searches[0].get("source_status", []) if searches else [],
        "saved_searches": searches[:10],
    }


@app.post("/api/jobs/bulk-select")
async def bulk_select_jobs(body: BulkSelectRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    updated = []
    for jid in body.job_ids:
        j = db.select_one("jobs", id=jid, user_id=user["id"])
        if not j:
            continue
        hist = list(j.get("status_history") or [])
        updates: Dict[str, Any] = {"selected": body.selected, "updated_at": utc_now()}
        if body.selected and j.get("application_status") == "Discovered":
            updates["application_status"] = "Shortlisted"
            hist.append({"status": "Shortlisted", "changed_at": utc_now(), "note": "Shortlisted by user"})
            updates["status_history"] = hist
        res = db.update_by_id("jobs", jid, user["id"], updates)
        if res:
            updated.append(res)
    if body.conversation_id and updated:
        if body.selected:
            db.append_conv_state_ids(user["id"], body.conversation_id, "shortlisted_job_ids", [j["id"] for j in updated])
        else:
            db.remove_conv_state_ids(user["id"], body.conversation_id, "shortlisted_job_ids", [j["id"] for j in updated])
    return {"updated": updated}


@app.put("/api/jobs/{job_id}/status")
async def update_job_status(job_id: str, body: JobStatusUpdateRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    j = db.select_one("jobs", id=job_id, user_id=user["id"])
    if not j:
        raise HTTPException(status_code=404, detail="Job not found.")
    hist = list(j.get("status_history") or [])
    hist.append({"status": body.application_status, "changed_at": utc_now(), "note": body.notes or "Updated manually"})
    updates: Dict[str, Any] = {
        "application_status": body.application_status,
        "status_history": hist,
        "updated_at": utc_now(),
    }
    if body.notes is not None:
        updates["notes"] = body.notes
    updated = db.update_by_id("jobs", job_id, user["id"], updates)
    return {"job": updated}


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    ok = db.delete_by_id("jobs", job_id, user["id"])
    if not ok:
        raise HTTPException(status_code=404, detail="Job not found.")
    return {"deleted": True}


# ======================== COMPANIES & REFERRAL CONTACTS ========================
@app.post("/api/companies/research")
async def research_companies(body: ResearchCompaniesRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    all_jobs = db.select_all("jobs", user_id=uid)
    targets = [j for j in all_jobs if body.job_ids and j["id"] in body.job_ids]
    if not targets:
        if body.conversation_id:
            conv = db.get_conversation(uid, body.conversation_id)
            short_ids = set(((conv or {}).get("workflow_state") or {}).get("shortlisted_job_ids") or [])
            targets = [j for j in all_jobs if j["id"] in short_ids]
        else:
            targets = [j for j in all_jobs if j.get("selected")]
    if not targets:
        raise HTTPException(status_code=400, detail="Please select at least one job to research.")

    aid = _log_activity(uid, "Company Researcher", f"Research {len(targets)} companies", "running", 25)
    results = []
    for j in targets[:6]:
        r = await research_company_and_contacts(
            uid,
            j,
            find_more=body.find_more,
            conversation_id=body.conversation_id,
        )
        results.append(r)
    _finish_activity(aid, uid, "awaiting_approval", f"Researched {len(results)} companies.")
    return {"results": results}


@app.get("/api/companies")
async def list_companies(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"companies": db.select_all("companies", user_id=user["id"], order_by="researched_at")}


@app.get("/api/contacts")
async def list_contacts(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"contacts": db.select_all("referral_contacts", user_id=user["id"], order_by="created_at")}


@app.put("/api/contacts/{contact_id}/approval")
async def update_contact_approval(contact_id: str, body: ContactApprovalRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    if body.approval_status not in ("approved", "rejected", "pending"):
        raise HTTPException(status_code=400, detail="Invalid approval_status.")
    updated = db.update_by_id("referral_contacts", contact_id, user["id"], {"approval_status": body.approval_status})
    if not updated:
        raise HTTPException(status_code=404, detail="Contact not found.")
    return {"contact": updated}


@app.put("/api/contacts/{contact_id}/email")
async def update_contact_email(contact_id: str, body: ContactEmailUpdateRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    email_val = body.email.strip()
    status_val = "user_provided" if email_val else "not_found"
    updated = db.update_by_id("referral_contacts", contact_id, user["id"], {"email": email_val, "email_verification_status": status_val})
    if not updated:
        raise HTTPException(status_code=404, detail="Contact not found.")
    return {"contact": updated}


# ======================== OUTREACH & GMAIL ========================
@app.post("/api/outreach/generate")
async def generate_outreach(body: OutreachGenerateRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    contacts = db.select_all("referral_contacts", user_id=uid)
    targets = [c for c in contacts if body.contact_ids and c["id"] in body.contact_ids]
    if not targets:
        targets = [c for c in contacts if c.get("approval_status") == "approved"]
    if not targets:
        raise HTTPException(status_code=400, detail="Approve at least one referral contact before generating outreach.")

    aid = _log_activity(uid, "Outreach Agent", f"Draft outreach for {len(targets)} contacts", "running", 35)
    jobs = {j["id"]: j for j in db.select_all("jobs", user_id=uid)}
    all_resumes = db.select_all("resumes", user_id=uid, order_by="created_at")

    created = []
    for c in targets[:10]:
        job = jobs.get(c.get("job_id") or "")
        if not job:
            # Match by company name
            for jv in jobs.values():
                if jv["company"].lower() == c["company"].lower():
                    job = jv
                    break
        if not job:
            continue
        job_resumes = [r for r in all_resumes if r.get("job_id") == job["id"] and not r.get("is_original")]
        target_resume = job_resumes[0] if job_resumes else None
        if not target_resume:
            orig_list = [r for r in all_resumes if r.get("is_original")]
            if orig_list:
                target_resume = await customize_resume_for_job(uid, job, orig_list[0])
        draft = await generate_outreach_drafts(uid, job, c, target_resume)
        created.append(draft)

    if body.conversation_id and created:
        db.append_conv_state_ids(uid, body.conversation_id, "outreach_ids", [d["id"] for d in created])
    _finish_activity(aid, uid, "awaiting_approval", f"Drafted {len(created)} outreach packages awaiting approval.")
    return {"outreach": created}


@app.get("/api/outreach")
async def list_outreach(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    msgs = db.select_all("outreach_messages", user_id=user["id"], order_by="created_at")
    jobs = {j["id"]: j for j in db.select_all("jobs", user_id=user["id"])}
    contacts = {c["id"]: c for c in db.select_all("referral_contacts", user_id=user["id"])}
    resumes = {r["id"]: r for r in db.select_all("resumes", user_id=user["id"])}
    enriched = []
    for m in msgs:
        r_obj = resumes.get(m.get("resume_id") or "")
        safe_resume = (
            {
                "id": r_obj["id"],
                "title": r_obj.get("title", ""),
                "file_name": r_obj.get("file_name", ""),
                "version": r_obj.get("version", 1),
                "status": r_obj.get("status", ""),
            }
            if r_obj
            else None
        )
        enriched.append({
            **m,
            "job": jobs.get(m.get("job_id") or ""),
            "contact": contacts.get(m.get("contact_id") or ""),
            "resume": safe_resume,
        })
    return {"outreach": enriched}


@app.put("/api/outreach/{outreach_id}")
async def update_outreach(outreach_id: str, body: OutreachUpdateRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    updates["updated_at"] = utc_now()
    updated = db.update_by_id("outreach_messages", outreach_id, user["id"], updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Outreach message not found.")
    return {"outreach": updated}


@app.post("/api/outreach/{outreach_id}/gmail-draft")
async def create_outreach_gmail_draft(outreach_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    msg = db.select_one("outreach_messages", id=outreach_id, user_id=uid)
    if not msg:
        raise HTTPException(status_code=404, detail="Outreach message not found.")
    contact = db.select_one("referral_contacts", id=msg.get("contact_id"), user_id=uid) or {}
    to_email = (contact.get("email") or "").strip()
    if not to_email:
        raise HTTPException(status_code=400, detail="This contact has no verified public email address. Use LinkedIn copy-ready messages or enter a verified email.")
    resume = db.select_one("resumes", id=msg.get("resume_id"), user_id=uid) if msg.get("resume_id") else None
    att = resume.get("customized_pdf_path") if resume else None

    try:
        draft_res = await create_gmail_draft(uid, to_email, msg["email_subject"], msg["email_body"], att)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    updated = db.update_by_id("outreach_messages", outreach_id, uid, {
        "gmail_draft_id": draft_res.get("id", ""),
        "status": "Approved",
        "updated_at": utc_now(),
    })
    return {"outreach": updated, "gmail_draft": draft_res}


@app.post("/api/outreach/{outreach_id}/send")
async def send_outreach_email(
    outreach_id: str,
    confirm: bool = Query(False),
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if not confirm:
        raise HTTPException(status_code=400, detail="Explicit user confirmation (confirm=true) is required before sending any email.")
    uid = user["id"]
    msg = db.select_one("outreach_messages", id=outreach_id, user_id=uid)
    if not msg:
        raise HTTPException(status_code=404, detail="Outreach message not found.")
    contact = db.select_one("referral_contacts", id=msg.get("contact_id"), user_id=uid) or {}
    to_email = (contact.get("email") or "").strip()
    if not to_email:
        raise HTTPException(status_code=400, detail="Contact has no verified public email address.")
    resume = db.select_one("resumes", id=msg.get("resume_id"), user_id=uid) if msg.get("resume_id") else None
    att = resume.get("customized_pdf_path") if resume else None

    try:
        sent = await send_gmail_message(uid, to_email, msg["email_subject"], msg["email_body"], msg.get("gmail_draft_id"), att)
        updated = db.update_by_id("outreach_messages", outreach_id, uid, {
            "gmail_message_id": sent.get("id", ""),
            "status": "Sent",
            "updated_at": utc_now(),
        })
        if msg.get("job_id"):
            j_rec = db.select_one("jobs", id=msg["job_id"], user_id=uid)
            if j_rec:
                hist = list(j_rec.get("status_history") or [])
                hist.append({"status": "Email sent", "changed_at": utc_now(), "note": f"Cold/referral email sent via Gmail to {to_email}"})
                cur_st = j_rec.get("application_status")
                next_st = cur_st if cur_st in ("Applied", "Assessment", "Interview scheduled", "Interview completed", "Offer", "Rejected") else "Email sent"
                db.update_by_id("jobs", j_rec["id"], uid, {"application_status": next_st, "status_history": hist, "updated_at": utc_now()})
        return {"outreach": updated, "gmail_message": sent}
    except ValueError as exc:
        db.update_by_id("outreach_messages", outreach_id, uid, {"status": "Failed", "updated_at": utc_now()})
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/gmail/auth-url")
async def gmail_auth_url(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, str]:
    try:
        return {"url": get_gmail_auth_url(user["id"])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/gmail/callback")
async def gmail_callback(code: str, state: str):
    front = settings.primary_frontend_url
    if not front:
        raise HTTPException(status_code=500, detail="FRONTEND_URL is not configured in production environment variables.")
    try:
        await handle_gmail_callback(code, state)
        return RedirectResponse(url=f"{front}/settings?gmail=connected")
    except Exception as exc:
        return RedirectResponse(url=f"{front}/settings?gmail_error={quote(str(exc), safe='')}")


# ======================== ONE-CLICK APPLICATION REVIEW & PREPARE ========================
@app.post("/api/applications/prepare")
async def prepare_applications(body: PrepareApplicationsRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """Master Orchestrator + Application Routing Agent: prepares company research and separate tailored resumes per selected job."""
    uid = user["id"]
    all_jobs = db.select_all("jobs", user_id=uid)
    targets = [j for j in all_jobs if body.job_ids and j["id"] in body.job_ids]
    conv = db.get_conversation(uid, body.conversation_id) if body.conversation_id else None
    if not targets:
        if conv:
            short_ids = set((conv.get("workflow_state") or {}).get("shortlisted_job_ids") or [])
            targets = [j for j in all_jobs if j["id"] in short_ids]
        else:
            targets = [j for j in all_jobs if j.get("selected")]
    if not targets:
        raise HTTPException(status_code=400, detail="Please select at least one job to prepare.")

    orig_resumes = db.select_all("resumes", user_id=uid, filters={"is_original": True})
    conv_res_id = (conv or {}).get("resume_id") or ((conv or {}).get("workflow_state") or {}).get("resume_id")
    base_resume = next((r for r in orig_resumes if r["id"] == conv_res_id), None) if conv_res_id else (orig_resumes[0] if orig_resumes else None)

    aid = _log_activity(uid, "CareerPilot", f"Prepare application packages for {len(targets)} selected job(s)", "running", 20)
    prepared: List[Dict[str, Any]] = []
    cust_ids: List[str] = []
    for j in targets[:8]:
        comp_res = await research_company_and_contacts(uid, j, conversation_id=body.conversation_id)
        cust_res = None
        if base_resume:
            existing_cust = db.select_all("resumes", user_id=uid, filters={"job_id": j["id"]})
            non_orig = [r for r in existing_cust if not r.get("is_original")]
            cust_res = non_orig[0] if non_orig else await customize_resume_for_job(uid, j, base_resume)
            if cust_res and cust_res.get("id"):
                cust_ids.append(cust_res["id"])
        contacts_for_job = db.select_all("referral_contacts", user_id=uid, filters={"job_id": j["id"]})
        route_info = determine_application_route(j, contacts_for_job, cust_res)
        pkg = await generate_application_package(uid, j, cust_res, comp_res.get("company"))

        refreshed_job = db.select_one("jobs", id=j["id"], user_id=uid) or j
        hist = list(refreshed_job.get("status_history") or [])
        if refreshed_job.get("application_status") not in ("Applied", "Email sent", "Assessment", "Interview scheduled", "Interview completed", "Offer", "Rejected"):
            next_st = "Application ready" if cust_res else "Company researched"
            hist.append({"status": next_st, "changed_at": utc_now(), "note": route_info["route_type"]})
            db.update_by_id("jobs", j["id"], uid, {"application_status": next_st, "status_history": hist, "updated_at": utc_now()})

        prepared.append({
            "job_id": j["id"],
            "company": comp_res.get("company"),
            "contacts_found": len(contacts_for_job),
            "customized_resume_id": cust_res["id"] if cust_res else None,
            "route": route_info,
            "cover_letter": pkg.get("cover_letter", ""),
            "form_data": pkg.get("form_data", {}),
        })

    if body.conversation_id and cust_ids:
        db.append_conv_state_ids(uid, body.conversation_id, "customized_resume_ids", cust_ids)
    _finish_activity(aid, uid, "awaiting_approval", f"Prepared {len(prepared)} application package(s). Review & approve contacts, resumes, and emails.")
    return {"prepared": prepared, "workflow": compute_user_workflow(uid)}


@app.get("/api/applications/ready")
async def get_applications_ready(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    """Centralized Application Ready + Connected Tracker payload linking each job to its company, contacts, customized resume, outreach, and interview prep."""
    uid = user["id"]
    all_jobs = db.select_all("jobs", user_id=uid, order_by="match_score")
    resumes = db.select_all("resumes", user_id=uid, order_by="created_at")
    companies = {c["name"].lower(): c for c in db.select_all("companies", user_id=uid) if c.get("name")}
    contacts = db.select_all("referral_contacts", user_id=uid, order_by="created_at")
    outreach_list = db.select_all("outreach_messages", user_id=uid, order_by="created_at")
    interviews = db.select_all("interview_sessions", user_id=uid, order_by="created_at")

    packages: List[Dict[str, Any]] = []
    for j in all_jobs:
        jid = j["id"]
        is_active = bool(j.get("selected")) or j.get("application_status") not in ("Discovered",)
        if not is_active:
            continue
        job_resumes = [r for r in resumes if r.get("job_id") == jid and not r.get("is_original")]
        cust_resume = job_resumes[0] if job_resumes else None
        safe_resume = (
            {
                "id": cust_resume["id"],
                "title": cust_resume.get("title", ""),
                "file_name": cust_resume.get("file_name", ""),
                "version": cust_resume.get("version", 1),
                "status": cust_resume.get("status", "drafted"),
            }
            if cust_resume
            else None
        )
        job_contacts = [
            c for c in contacts
            if c.get("job_id") == jid or (c.get("company", "").lower() == j.get("company", "").lower())
        ]
        approved_contacts = [c for c in job_contacts if c.get("approval_status") == "approved"]
        job_outreach = [
            o for o in outreach_list
            if o.get("job_id") == jid
        ]
        job_interviews = [iv for iv in interviews if iv.get("job_id") == jid]
        comp_info = companies.get((j.get("company") or "").lower())
        route_info = determine_application_route(j, job_contacts, cust_resume)
        strategy_info = recommend_job_outreach_strategy(j, job_contacts, cust_resume)
        pkg = ((cust_resume or {}).get("structured_data") or {}).get("_application_package") or {}
        if not pkg.get("form_data"):
            profile = db.select_one("profiles", id=uid) or {}
            pkg = {"cover_letter": pkg.get("cover_letter") or "", "form_data": _build_verified_form_data(profile, j, cust_resume, pkg.get("cover_letter") or "")}

        packages.append({
            "job": j,
            "company": comp_info,
            "customized_resume": safe_resume,
            "cover_letter": pkg.get("cover_letter", ""),
            "form_data": pkg.get("form_data", {}),
            "contacts": job_contacts,
            "approved_contacts": approved_contacts,
            "outreach": job_outreach,
            "interview_sessions_count": len(job_interviews),
            "route": route_info,
            "strategy": strategy_info,
            "follow_up_schedule": build_followup_schedule(),
        })

    return {"applications": packages}


# ======================== INTERVIEW PREPARATION ========================"#} ,Target:
@app.get("/api/interview/sessions")
async def list_interview_sessions(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    sessions = db.select_all("interview_sessions", user_id=user["id"], order_by="created_at")
    return {"sessions": sessions}


@app.post("/api/interview/prep-kit")
async def create_prep_kit(body: InterviewPrepRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    job = db.select_one("jobs", id=body.job_id, user_id=uid)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    aid = _log_activity(uid, "Interview Coach", f"Prep kit for {job['title']} @ {job['company']}", "running", 40)
    session = await generate_interview_prep_kit(uid, job)
    if body.conversation_id and session.get("id"):
        db.append_conv_state_ids(uid, body.conversation_id, "interview_ids", [session["id"]])
    _finish_activity(aid, uid, "completed", "Interview preparation kit generated.")
    return {"session": session}


@app.post("/api/interview/mock/start")
async def start_mock(body: MockInterviewStartRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    job = db.select_one("jobs", id=body.job_id, user_id=uid)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    session = await start_mock_interview(uid, job, body.mode)
    if body.conversation_id and session.get("id"):
        db.append_conv_state_ids(uid, body.conversation_id, "interview_ids", [session["id"]])
    return {"session": session}


@app.post("/api/interview/mock/answer")
async def answer_mock(body: MockInterviewAnswerRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    try:
        session = await evaluate_mock_answer(user["id"], body.session_id, body.answer)
        return {"session": session}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ======================== AGENT ACTIVITY & NOTIFICATIONS ========================
@app.get("/api/activities")
async def list_activities(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"activities": await _run_db(db.select_all, "agent_activities", user_id=user["id"], order_by="started_at")}


@app.get("/api/search-runs/{run_id}")
async def get_search_run_endpoint(run_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    from .agents.orchestrator import get_search_run
    run = await _run_db(get_search_run, user["id"], run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Search run not found.")
    return {"search_run": run}


@app.get("/api/conversations/{conversation_id}/search-run")
async def get_conversation_search_run_endpoint(
    conversation_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    from .agents.orchestrator import get_latest_search_run
    run = await _run_db(get_latest_search_run, user["id"], conversation_id)
    return {"search_run": run}


@app.get("/api/agents/status")
async def get_agents_status(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    activities = db.select_all("agent_activities", user_id=uid, order_by="started_at")
    jobs = db.select_all("jobs", user_id=uid)
    companies = db.select_all("companies", user_id=uid)
    contacts = db.select_all("referral_contacts", user_id=uid)
    resumes = db.select_all("resumes", user_id=uid)
    outreach = db.select_all("outreach_messages", user_id=uid)
    interviews = db.select_all("interview_sessions", user_id=uid)

    def latest_for(aliases: List[str]) -> Optional[Dict[str, Any]]:
        for a in activities:
            if a.get("agent_name") in aliases:
                return a
        return None

    def map_status(act: Optional[Dict[str, Any]]) -> str:
        if not act:
            return "Idle"
        st = (act.get("status") or "").lower()
        if st == "running":
            return "Working"
        if st == "awaiting_approval":
            return "Awaiting User Approval"
        if st == "failed":
            return "Failed"
        if st == "completed":
            return "Completed"
        return "Idle"

    agents_meta = [
        {
            "key": "orchestrator",
            "name": "CareerPilot Master Orchestrator",
            "aliases": ["CareerPilot"],
            "description": "Your central AI coordinator that understands your instructions and delegates tasks to specialized agents.",
            "output_count": len([a for a in activities if a.get("agent_name") == "CareerPilot" and a.get("status") == "completed"]),
            "output_label": "tasks coordinated",
            "route": "/",
        },
        {
            "key": "job_hunter",
            "name": "Job Hunter",
            "aliases": ["Job Hunter"],
            "description": "Searches accessible public job platforms, filters expired listings, removes duplicates, and collects official links.",
            "output_count": len(jobs),
            "output_label": "jobs discovered",
            "route": "/jobs",
        },
        {
            "key": "job_matcher",
            "name": "Job Matcher",
            "aliases": ["Job Matcher"],
            "description": "Compares skills, experience, projects, education, and location using weighted 0-100 scoring.",
            "output_count": sum(1 for j in jobs if (j.get("match_score") or 0) > 0),
            "output_label": "jobs scored",
            "route": "/jobs",
        },
        {
            "key": "company_researcher",
            "name": "Company & Referral Researcher",
            "aliases": ["Company Researcher"],
            "description": "Researches selected companies, tech stacks, and public employee/recruiter profiles for review.",
            "output_count": len(companies) + len(contacts),
            "output_label": f"{len(companies)} companies / {len(contacts)} contacts",
            "route": "/companies",
        },
        {
            "key": "resume_customizer",
            "name": "Resume Customizer",
            "aliases": ["Resume Studio", "Resume Analysis Agent"],
            "description": "Tailors PDF/DOCX resumes for selected jobs while preserving formatting and never inventing facts.",
            "output_count": sum(1 for r in resumes if not r.get("is_original")),
            "output_label": "tailored resumes",
            "route": "/customized-resumes",
        },
        {
            "key": "outreach_agent",
            "name": "Email & LinkedIn Outreach Agent",
            "aliases": ["Outreach Agent"],
            "description": "Drafts natural referral emails, LinkedIn connection requests, and follow-ups awaiting explicit approval.",
            "output_count": len(outreach),
            "output_label": "outreach drafts",
            "route": "/outreach",
        },
        {
            "key": "interview_coach",
            "name": "Interview Coach",
            "aliases": ["Interview Coach"],
            "description": "Builds personalized technical/DSA/SQL/HR prep kits and evaluates live 1-on-1 mock interview answers.",
            "output_count": len(interviews),
            "output_label": "prep & mock sessions",
            "route": "/interview",
        },
    ]

    agent_cards = []
    for meta in agents_meta:
        act = latest_for(meta["aliases"])
        agent_cards.append({
            "key": meta["key"],
            "name": meta["name"],
            "description": meta["description"],
            "status": map_status(act),
            "current_task": act.get("command") if act and act.get("status") == "running" else "",
            "last_activity": act.get("summary") or act.get("command") if act else "No runs recorded yet",
            "last_timestamp": (act.get("completed_at") or act.get("started_at")) if act else None,
            "output_count": meta["output_count"],
            "output_label": meta["output_label"],
            "route": meta["route"],
        })

    shortlisted_count = sum(1 for j in jobs if j.get("selected"))
    approved_contacts = sum(1 for c in contacts if c.get("approval_status") == "approved")
    applied_count = sum(1 for j in jobs if j.get("application_status") in ("Applied", "Assessment", "Interview", "Offer"))

    workflow_nodes = [
        {"id": "user_request", "label": "USER REQUEST", "status": "Completed" if activities else "Waiting"},
        {"id": "orchestrator", "label": "MASTER ORCHESTRATOR", "status": agent_cards[0]["status"]},
        {"id": "job_hunter", "label": "JOB HUNTER", "status": agent_cards[1]["status"]},
        {"id": "job_matcher", "label": "JOB MATCHER", "status": agent_cards[2]["status"]},
        {"id": "user_selects", "label": "USER SELECTS JOBS", "status": "Completed" if shortlisted_count > 0 else ("Awaiting User Approval" if jobs else "Waiting")},
        {"id": "company_research", "label": "COMPANY & REFERRAL RESEARCHER", "status": agent_cards[3]["status"]},
        {"id": "resume_customizer", "label": "RESUME CUSTOMIZER", "status": agent_cards[4]["status"]},
        {"id": "outreach", "label": "EMAIL & LINKEDIN OUTREACH", "status": agent_cards[5]["status"] if approved_contacts > 0 or outreach else ("Awaiting User Approval" if contacts else "Waiting")},
        {"id": "tracker", "label": "APPLICATION TRACKER", "status": "Completed" if applied_count > 0 else ("Awaiting User Approval" if shortlisted_count > 0 else "Waiting")},
        {"id": "interview_coach", "label": "INTERVIEW COACH", "status": agent_cards[6]["status"]},
    ]

    return {
        "orchestrator": agent_cards[0],
        "agents": agent_cards[1:],
        "workflow": workflow_nodes,
        "recent_activities": activities[:20],
    }


@app.get("/api/notifications")
async def list_notifications(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"notifications": db.select_all("notifications", user_id=user["id"], order_by="created_at")}


@app.post("/api/notifications/{notif_id}/read")
async def mark_notification_read(notif_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    updated = db.update_by_id("notifications", notif_id, user["id"], {"read": True})
    return {"notification": updated}


@app.post("/api/notifications/read-all")
async def mark_all_notifications_read(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    rows = db.select_all("notifications", user_id=user["id"])
    count = 0
    for r in rows:
        if not r.get("read"):
            db.update_by_id("notifications", r["id"], user["id"], {"read": True})
            count += 1
    return {"marked_read": count}


@app.get("/api/notifications/preferences")
async def get_notification_preferences(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"preferences": get_notification_prefs(user["id"], include_secrets=False)}


@app.put("/api/notifications/preferences")
async def update_notification_preferences(
    body: NotificationPrefsUpdateRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    prefs = save_notification_prefs(user["id"], body.model_dump(exclude_none=True))
    return {"preferences": prefs}


# ======================== V2 HR RADAR, BATCH SCORING, STRATEGY & ROLE READINESS ========================
@app.get("/api/hr-radar")
async def list_hr_radar_endpoint(
    conversation_id: Optional[str] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"posts": list_hr_radar_posts(user["id"], conversation_id)}


@app.post("/api/hr-radar/discover")
async def discover_hr_radar_endpoint(
    body: HrRadarDiscoverRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return await discover_hr_posts(
        user_id=user["id"],
        role_query=body.role_query,
        location=body.location,
        limit=body.limit,
        conversation_id=body.conversation_id,
    )


@app.post("/api/hr-radar/analyze")
async def analyze_hr_radar_endpoint(
    body: HrRadarAnalyzeRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    if not body.raw_text.strip():
        raise HTTPException(status_code=400, detail="Post text is required.")
    post = await analyze_hr_post(
        user_id=user["id"],
        raw_text=body.raw_text.strip(),
        post_url=body.post_url,
        author_name=body.author_name,
        designation=body.designation,
        company=body.company,
        post_date=body.post_date,
        source_name="User Submitted LinkedIn Post" if body.post_url or body.raw_text else "LinkedIn Post",
        conversation_id=body.conversation_id,
    )
    return {"post": post}


@app.put("/api/hr-radar/{post_id}/approval")
async def approve_hr_radar_endpoint(
    post_id: str,
    body: HrRadarApprovalRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    post = update_hr_post_approval(user["id"], post_id, body.approval_status)
    if not post:
        raise HTTPException(status_code=404, detail="HR Radar post not found.")
    return {"post": post}


@app.get("/api/jobs/scoring-weights")
async def get_weights_endpoint(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"weights": get_scoring_weights(user["id"])}


@app.put("/api/jobs/scoring-weights")
async def update_weights_endpoint(
    body: ScoringWeightsRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    w = save_scoring_weights(user["id"], body.model_dump())
    return {"weights": w}


@app.post("/api/jobs/batch-analyze")
async def batch_analyze_jobs_endpoint(
    body: BatchAnalyzeRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    uid = user["id"]
    conv = db.get_conversation(uid, body.conversation_id) if body.conversation_id else None
    conv_prefs = (conv or {}).get("preferences") or None
    jids = body.job_ids or (((conv or {}).get("workflow_state") or {}).get("job_ids") or None)
    scored = await score_jobs_for_user(uid, jids, preferences_override=conv_prefs)
    contacts = db.select_all("referral_contacts", user_id=uid)
    cust_resumes = [r for r in db.select_all("resumes", user_id=uid) if not r.get("is_original")]
    for j in scored:
        jc = [c for c in contacts if c.get("job_id") == j["id"] or (c.get("company") or "").lower() == (j.get("company") or "").lower()]
        j["strategy"] = recommend_job_outreach_strategy(j, jc)
    summary = compute_batch_summary(scored, contacts, cust_resumes)
    return {"jobs": scored, "batch_summary": summary}


@app.get("/api/jobs/{job_id}/strategy")
async def get_job_strategy_endpoint(
    job_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    uid = user["id"]
    j = db.select_one("jobs", id=job_id, user_id=uid)
    if not j:
        raise HTTPException(status_code=404, detail="Job not found.")
    contacts = [
        c for c in db.select_all("referral_contacts", user_id=uid)
        if c.get("job_id") == job_id or (c.get("company") or "").lower() == (j.get("company") or "").lower()
    ]
    cust = next((r for r in db.select_all("resumes", user_id=uid) if r.get("job_id") == job_id and not r.get("is_original")), None)
    return {
        "job_id": job_id,
        "strategy": recommend_job_outreach_strategy(j, contacts, cust),
        "follow_up_schedule": build_followup_schedule(),
    }


@app.post("/api/outreach/{outreach_id}/analyze-reply")
async def analyze_hr_reply_endpoint(
    outreach_id: str,
    body: AnalyzeReplyRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        return await analyze_hr_reply(user["id"], outreach_id, body.reply_text)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/profiles/role-readiness")
async def get_role_readiness_endpoint(
    resume_id: Optional[str] = None,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    return {"roles": evaluate_role_readiness(user["id"], resume_id)}


# ======================== CONTINUOUS MONITORING & JOB ALERTS ========================
@app.get("/api/monitors")
async def list_monitors_endpoint(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"monitors": list_monitor_profiles(user["id"])}


@app.post("/api/monitors")
async def create_or_update_monitor(
    body: MonitorProfileUpsertRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    monitor = upsert_monitor_profile(user["id"], body.model_dump())
    return {"monitor": monitor}


@app.put("/api/monitors/{monitor_id}")
async def update_monitor_by_id(
    monitor_id: str,
    body: MonitorProfileUpsertRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    monitor = upsert_monitor_profile(user["id"], body.model_dump(exclude_none=True), monitor_id=monitor_id)
    return {"monitor": monitor}


@app.delete("/api/monitors/{monitor_id}")
async def remove_monitor(monitor_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    ok = delete_monitor_profile(user["id"], monitor_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Monitor profile not found.")
    return {"deleted": True}


@app.post("/api/monitors/{monitor_id}/run")
async def trigger_monitor_now(monitor_id: str, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    try:
        res = await run_monitor_cycle(user["id"], monitor_id)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.api_route("/api/cron/run-monitors", methods=["GET", "POST"])
async def trigger_due_monitors_cron(
    x_cron_secret: Optional[str] = Header(default=None, alias="X-Cron-Secret"),
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> Dict[str, Any]:
    """Protected external cron trigger so background monitoring runs 24/7 even on sleeping free-tier hosts."""
    expected = settings.CRON_SECRET
    if not expected:
        raise HTTPException(status_code=403, detail="CRON_SECRET is not configured on the backend.")
    provided = (x_cron_secret or "").strip()
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid or missing cron secret.")
    ran = await run_due_monitors_once()
    return {"status": "ok", "ran_monitors": ran, "timestamp": utc_now()}


@app.get("/api/gmail/labels")
async def get_gmail_labels_endpoint(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    try:
        labels = await list_gmail_labels(user["id"])
        return {"labels": labels}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/alerts/ingest-gmail")
async def ingest_gmail_alerts_endpoint(
    body: IngestGmailAlertsRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    uid = user["id"]
    prefs = get_notification_prefs(uid)
    conv_prefs = None
    if body.conversation_id:
        conv = db.get_conversation(uid, body.conversation_id)
        conv_prefs = (conv or {}).get("preferences") or None
    try:
        res = await ingest_gmail_job_alerts(
            user_id=uid,
            label_id=body.label_id or prefs.get("gmail_alert_label") or None,
            max_emails=body.max_emails,
            conversation_id=body.conversation_id,
            preferences_override=conv_prefs,
        )
        notif_res = await dispatch_job_notifications(uid, res.get("new_jobs") or [], conversation_id=body.conversation_id or "")
        return {**res, "notifications_sent": notif_res}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/alerts/parse-email")
async def parse_email_alert_endpoint(
    body: IngestEmailAlertRequest,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    uid = user["id"]
    conv_prefs = None
    if body.conversation_id:
        conv = db.get_conversation(uid, body.conversation_id)
        conv_prefs = (conv or {}).get("preferences") or None
    res = await ingest_raw_alert_email(
        user_id=uid,
        sender=body.sender,
        subject=body.subject,
        text_body=body.text_body,
        html_body=body.html_body,
        received_at=body.received_at or "",
        conversation_id=body.conversation_id,
        preferences_override=conv_prefs,
    )
    notif_res = {}
    if res.get("new_jobs"):
        notif_res = await dispatch_job_notifications(uid, res["new_jobs"], conversation_id=body.conversation_id or "")
    return {**res, "notifications_sent": notif_res}


@app.get("/api/integrations/sources")
async def get_integrations_sources(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    raw_sources = await check_all_job_sources()
    user_settings = db.get_user_settings_raw(uid)
    gmail_connected = bool(user_settings.get("gmail_email"))
    rows = db.select_all("saved_searches", user_id=uid, order_by="created_at")
    alert_sync_row = next((r for r in rows if r.get("query") == "__ALERT_SYNC__"), None)
    last_alert_sync = ((alert_sync_row or {}).get("source_status") or {}).get("last_sync_at", "")
    latest_search = next((r for r in rows if r.get("query") not in ("__CONV__", MONITOR_QUERY_TAG, NOTIF_PREF_QUERY_TAG, "__ALERT_SYNC__", HR_RADAR_QUERY_TAG, WEIGHTS_QUERY_TAG, LINKEDIN_CFG_TAG)), None)
    last_search_at = (latest_search or {}).get("created_at", "")

    def _map_status(src_row: Dict[str, Any]) -> Dict[str, Any]:
        st = (src_row.get("status") or "").lower()
        name = src_row.get("source") or ""
        supports_alert_ingest = any(k in name.lower() for k in ("linkedin", "naukri", "indeed", "internshala", "wellfound", "foundit", "cutshort"))
        if st in ("ok", "connected", "no_results"):
            conn_state = "Connected"
        elif supports_alert_ingest and gmail_connected:
            conn_state = "Connected via Job Alerts"
        elif st in ("restricted", "unavailable", "rate_limited", "login_required", "blocked"):
            conn_state = "Access restricted" if st in ("restricted", "blocked") else "Authorization required"
        else:
            conn_state = "Not connected"
        return {
            "source": name,
            "connection_status": conn_state,
            "access_method": src_row.get("access_type") or "Public Feed",
            "last_sync_at": last_alert_sync if supports_alert_ingest and gmail_connected else (last_search_at if st == "ok" else ""),
            "error_details": "" if conn_state.startswith("Connected") else (src_row.get("message") or ""),
            "supports_job_alerts": supports_alert_ingest,
        }

    mapped = [_map_status(s) for s in raw_sources]
    mapped.append(
        {
            "source": "Gmail Job Alert Email Agent",
            "connection_status": "Connected" if gmail_connected else "Authorization required",
            "access_method": "Authorized Gmail OAuth2 (read-only alerts)",
            "last_sync_at": last_alert_sync,
            "error_details": "" if gmail_connected else "Connect Gmail in Settings to ingest job-alert emails from LinkedIn, Naukri, Indeed & Internshala.",
            "supports_job_alerts": True,
        }
    )
    return {
        "sources": mapped,
        "gmail_connected": gmail_connected,
        "gmail_email": user_settings.get("gmail_email", ""),
        "linkedin_connectivity": get_linkedin_connectivity_status(uid),
    }


# ======================== REALISTIC LINKEDIN OAUTH2 CONNECTIVITY ========================
@app.get("/api/integrations/linkedin")
async def get_linkedin_integration_status(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"linkedin": get_linkedin_connectivity_status(user["id"])}


@app.put("/api/linkedin/config")
async def save_linkedin_config(body: LinkedInConfigRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return {"linkedin": save_linkedin_app_creds(user["id"], body.client_id, body.client_secret)}


@app.put("/api/linkedin/saved-searches")
async def save_linkedin_saved_searches(body: SavedSearchUrlsRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    try:
        return {"linkedin": save_saved_search_urls(user["id"], body.urls)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/linkedin/auth-url")
async def linkedin_auth_url(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, str]:
    try:
        return {"url": get_linkedin_auth_url(user["id"])}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/linkedin/callback")
async def linkedin_callback(code: str, state: str):
    front = settings.primary_frontend_url
    if not front:
        raise HTTPException(status_code=500, detail="FRONTEND_URL is not configured in production environment variables.")
    try:
        res = await handle_linkedin_callback(code, state)
        name = quote(str(res.get("profile", {}).get("name", "") or ""), safe="")
        return RedirectResponse(url=f"{front}/settings?linkedin=connected&member={name}")
    except Exception as exc:
        return RedirectResponse(url=f"{front}/settings?linkedin_error={quote(str(exc), safe='')}")


@app.post("/api/linkedin/test")
async def linkedin_test(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return await test_linkedin_connection(user["id"])


@app.post("/api/linkedin/disconnect")
async def linkedin_disconnect(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    disconnect_linkedin(user["id"])
    return {"linkedin": get_linkedin_connectivity_status(user["id"])}


# ======================== SETTINGS (SERVER-SIDE SECRETS) ========================
@app.get("/api/settings")
async def get_settings(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    s = db.get_user_settings_raw(user["id"])
    eff_gem = s.get("gemini_api_key") or settings.GEMINI_API_KEY
    eff_groq = s.get("groq_api_key") or settings.GROQ_API_KEY
    eff_sb_url = s.get("supabase_url") or settings.SUPABASE_URL
    eff_sb_anon = s.get("supabase_anon_key") or settings.SUPABASE_ANON_KEY
    eff_sb_srv = s.get("supabase_service_role_key") or settings.SUPABASE_SERVICE_ROLE_KEY
    eff_gid = s.get("google_client_id") or settings.GOOGLE_CLIENT_ID
    eff_gsec = s.get("google_client_secret") or settings.GOOGLE_CLIENT_SECRET

    return {
        "gemini": {
            "connected": bool(eff_gem),
            "masked_key": _mask_secret(eff_gem),
            "model": s.get("gemini_model") or "",
        },
        "groq": {
            "connected": bool(eff_groq),
            "masked_key": _mask_secret(eff_groq),
            "model": s.get("groq_model") or "llama-3.3-70b-versatile",
        },
        "supabase": {
            "connected": settings.supabase_configured,
            "url": eff_sb_url,
            "masked_anon_key": _mask_secret(eff_sb_anon),
            "has_service_role": bool(eff_sb_srv),
            "mode": db.active_mode,
        },
        "gmail": {
            "oauth_configured": bool(eff_gid and eff_gsec),
            "connected": bool((s.get("gmail_tokens") or {}).get("access_token")),
            "email": s.get("gmail_email") or "",
        },
    }


@app.put("/api/settings")
async def update_settings(body: SettingsUpdateRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    existing = db.get_user_settings_raw(uid)
    existing["user_id"] = uid
    for field in [
        "gemini_api_key",
        "gemini_model",
        "groq_api_key",
        "groq_model",
        "supabase_url",
        "supabase_anon_key",
        "supabase_service_role_key",
        "google_client_id",
        "google_client_secret",
    ]:
        val = getattr(body, field)
        if val is not None and val != "":
            existing[field] = val.strip()
    existing["updated_at"] = utc_now()
    db.upsert("user_settings", existing, conflict_cols=["user_id"])
    return await get_settings(user)


@app.post("/api/settings/test-gemini")
async def test_gemini_connection(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    s = db.get_user_settings_raw(user["id"])
    key = (s.get("gemini_api_key") or settings.GEMINI_API_KEY or "").strip()
    if not key:
        return {"ok": False, "error": "Gemini API key is not set. Get a free key at https://aistudio.google.com/apikey"}
    try:
        models = await llm_service.list_gemini_models(key)
        best = await llm_service.pick_best_gemini_model(key, s.get("gemini_model") or "")
        return {
            "ok": True,
            "selected_model": best,
            "available_models": models[:10],
            "message": f"Connected to Google Gemini API. Recommended free-tier model: {best}",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/api/settings/test-groq")
async def test_groq_connection(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    s = db.get_user_settings_raw(user["id"])
    key = (s.get("groq_api_key") or settings.GROQ_API_KEY or "").strip()
    if not key:
        return {"ok": False, "error": "Groq API key is not set."}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"})
            if r.status_code != 200:
                return {"ok": False, "error": f"Groq returned HTTP {r.status_code}: {r.text}"}
            models = [m["id"] for m in r.json().get("data", [])][:10]
            return {"ok": True, "available_models": models, "message": "Connected to Groq free-tier backup provider."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/api/settings/test-supabase")
async def test_supabase_connection(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    eff = db.get_effective_supabase(user["id"])
    if not eff["url"] or not eff["anon_key"]:
        return {
            "ok": False,
            "error": "Supabase URL, Anon Key, and Service Role Key are not configured yet. Currently running in local SQLite mode.",
        }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            auth_r = await client.get(
                f"{eff['url']}/auth/v1/settings",
                headers={"apikey": eff["anon_key"]},
            )
            if auth_r.status_code != 200:
                return {"ok": False, "error": f"Supabase Auth check failed (HTTP {auth_r.status_code})."}
            if eff["service_key"]:
                db_r = await client.get(
                    f"{eff['url']}/rest/v1/profiles?select=id&limit=1",
                    headers={"apikey": eff["service_key"], "Authorization": f"Bearer {eff['service_key']}"},
                )
                if db_r.status_code >= 400:
                    return {"ok": False, "error": f"Supabase Auth OK, but schema.sql tables missing or unreachable (HTTP {db_r.status_code}). Run supabase/schema.sql first."}
                st_r = await client.get(
                    f"{eff['url']}/storage/v1/bucket/resumes",
                    headers={"apikey": eff["service_key"], "Authorization": f"Bearer {eff['service_key']}"},
                )
                if st_r.status_code >= 400:
                    return {"ok": False, "error": "Supabase Auth & Tables OK, but private 'resumes' Storage bucket not found. Run supabase/schema.sql."}
            return {"ok": True, "message": "Connected to Supabase Auth, PostgreSQL tables, and private 'resumes' Storage bucket."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/api/settings/test-gmail")
async def test_gmail(user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    return await test_gmail_connection(user["id"])


@app.post("/api/settings/disconnect")
async def disconnect_provider(body: DisconnectProviderRequest, user: Dict[str, Any] = Depends(get_current_user)) -> Dict[str, Any]:
    uid = user["id"]
    p = body.provider.lower()
    if p == "gmail":
        disconnect_gmail(uid)
    elif p == "gemini":
        s = db.get_user_settings_raw(uid)
        s["user_id"] = uid
        s["gemini_api_key"] = ""
        s["gemini_model"] = ""
        s["updated_at"] = utc_now()
        db.upsert("user_settings", s, conflict_cols=["user_id"])
    elif p == "groq":
        s = db.get_user_settings_raw(uid)
        s["user_id"] = uid
        s["groq_api_key"] = ""
        s["updated_at"] = utc_now()
        db.upsert("user_settings", s, conflict_cols=["user_id"])
    else:
        raise HTTPException(status_code=400, detail="Unsupported provider.")
    return await get_settings(user)

