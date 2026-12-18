from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class AuthRequest(BaseModel):
    email: str
    password: str
    full_name: Optional[str] = ""


class ResendVerificationRequest(BaseModel):
    email: str


class VerifyEmailRequest(BaseModel):
    token_hash: Optional[str] = None
    type: Optional[str] = "signup"
    code: Optional[str] = None
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class ProfileUpdate(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None
    linkedin_url: Optional[str] = None
    github_url: Optional[str] = None
    portfolio_url: Optional[str] = None
    headline: Optional[str] = None
    summary: Optional[str] = None
    skills: Optional[List[str]] = None
    experience: Optional[List[Dict[str, Any]]] = None
    education: Optional[List[Dict[str, Any]]] = None
    projects: Optional[List[Dict[str, Any]]] = None
    certifications: Optional[List[str]] = None


class ConversationCreateRequest(BaseModel):
    title: Optional[str] = "New Job Search"
    resume_id: Optional[str] = None


class ConversationUpdateRequest(BaseModel):
    title: Optional[str] = None
    resume_id: Optional[str] = None
    preferences: Optional[Dict[str, Any]] = None
    workflow_state: Optional[Dict[str, Any]] = None


class JobPreferencesUpdate(BaseModel):
    target_roles: List[str] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)
    preferred_locations: List[str] = Field(default_factory=list)
    experience_level: str = "entry"
    expected_salary: str = ""
    salary_min: Optional[str] = ""
    salary_max: Optional[str] = ""
    work_mode: str = "any"
    work_modes: List[str] = Field(default_factory=list)
    employment_type: str = "full-time"
    employment_types: List[str] = Field(default_factory=list)
    preferred_industries: List[str] = Field(default_factory=list)
    additional_requirements: str = ""
    conversation_id: Optional[str] = None


class CommandRequest(BaseModel):
    command: str
    conversation_id: Optional[str] = None
    context: Optional[Dict[str, Any]] = None


class JobSearchRequest(BaseModel):
    role: Optional[str] = ""
    roles: List[str] = Field(default_factory=list)
    skills: List[str] = Field(default_factory=list)
    location: Optional[str] = ""
    experience_level: Optional[str] = ""
    work_mode: Optional[str] = ""
    work_modes: List[str] = Field(default_factory=list)
    employment_type: Optional[str] = ""
    employment_types: List[str] = Field(default_factory=list)
    preferred_industries: List[str] = Field(default_factory=list)
    limit: int = 25
    conversation_id: Optional[str] = None
    posted_within_days: Optional[int] = None
    exclude_shown_companies: bool = False


class BulkSelectRequest(BaseModel):
    job_ids: List[str]
    selected: bool = True
    conversation_id: Optional[str] = None


class JobStatusUpdateRequest(BaseModel):
    application_status: str
    notes: Optional[str] = None
    conversation_id: Optional[str] = None


class ResearchCompaniesRequest(BaseModel):
    job_ids: Optional[List[str]] = None
    conversation_id: Optional[str] = None
    find_more: bool = False


class ContactApprovalRequest(BaseModel):
    approval_status: str  # approved / rejected / pending


class ContactEmailUpdateRequest(BaseModel):
    email: str


class DisconnectProviderRequest(BaseModel):
    provider: str  # gemini / groq / gmail


class CustomizeResumeRequest(BaseModel):
    job_ids: Optional[List[str]] = None
    resume_id: Optional[str] = None
    conversation_id: Optional[str] = None


class ResumeUpdateRequest(BaseModel):
    structured_data: Optional[Dict[str, Any]] = None
    summary: Optional[str] = None
    skills: Optional[List[str]] = None
    status: Optional[str] = None


class PrepareApplicationsRequest(BaseModel):
    job_ids: Optional[List[str]] = None
    conversation_id: Optional[str] = None


class OutreachGenerateRequest(BaseModel):
    job_ids: Optional[List[str]] = None
    contact_ids: Optional[List[str]] = None
    conversation_id: Optional[str] = None


class OutreachUpdateRequest(BaseModel):
    email_subject: Optional[str] = None
    email_body: Optional[str] = None
    linkedin_connection_note: Optional[str] = None
    linkedin_referral_message: Optional[str] = None
    follow_up_message: Optional[str] = None
    follow_up_date: Optional[str] = None
    status: Optional[str] = None


class InterviewPrepRequest(BaseModel):
    job_id: str
    conversation_id: Optional[str] = None


class MockInterviewStartRequest(BaseModel):
    job_id: str
    mode: str = "mock_technical"  # mock_technical / mock_hr
    conversation_id: Optional[str] = None


class MockInterviewAnswerRequest(BaseModel):
    session_id: str
    answer: str


class SettingsUpdateRequest(BaseModel):
    gemini_api_key: Optional[str] = None
    gemini_model: Optional[str] = None
    groq_api_key: Optional[str] = None
    groq_model: Optional[str] = None
    supabase_url: Optional[str] = None
    supabase_anon_key: Optional[str] = None
    supabase_service_role_key: Optional[str] = None
    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None


class MonitorProfileUpsertRequest(BaseModel):
    name: Optional[str] = "Python Developer Monitor"
    conversation_id: Optional[str] = None
    role: str = "Python Developer"
    skills: List[str] = Field(default_factory=list)
    location: str = "India"
    experience_level: str = "entry"
    work_mode: str = "any"
    employment_type: str = "full-time"
    interval_minutes: int = 180
    hr_interval_minutes: int = 300
    enabled: bool = True
    auto_prepare: bool = True
    include_gmail_alerts: bool = True
    include_hr_radar: bool = True
    high_match_threshold: int = 70


class NotificationPrefsUpdateRequest(BaseModel):
    notify_mode: Optional[str] = None  # all / high_match / daily_digest
    high_match_threshold: Optional[int] = None
    in_app_enabled: Optional[bool] = None
    browser_enabled: Optional[bool] = None
    email_enabled: Optional[bool] = None
    telegram_enabled: Optional[bool] = None
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    gmail_alert_label: Optional[str] = None


class IngestEmailAlertRequest(BaseModel):
    sender: str
    subject: str
    text_body: str = ""
    html_body: str = ""
    received_at: Optional[str] = ""
    conversation_id: Optional[str] = None


class IngestGmailAlertsRequest(BaseModel):
    label_id: Optional[str] = None
    max_emails: int = 12
    conversation_id: Optional[str] = None


class HrRadarDiscoverRequest(BaseModel):
    role_query: str = "Python Developer OR Data Analyst OR MERN"
    location: str = "India"
    limit: int = 12
    conversation_id: Optional[str] = None


class HrRadarAnalyzeRequest(BaseModel):
    raw_text: str
    post_url: str = ""
    author_name: str = ""
    designation: str = ""
    company: str = ""
    post_date: str = ""
    conversation_id: Optional[str] = None


class HrRadarApprovalRequest(BaseModel):
    approval_status: str = "approved"


class ScoringWeightsRequest(BaseModel):
    skills: int = 30
    eligibility: int = 25
    freshness: int = 20
    role: int = 15
    location: int = 10


class BatchAnalyzeRequest(BaseModel):
    job_ids: Optional[List[str]] = None
    conversation_id: Optional[str] = None


class AnalyzeReplyRequest(BaseModel):
    reply_text: str


class LinkedInConfigRequest(BaseModel):
    client_id: str = ""
    client_secret: str = ""


class SavedSearchUrlsRequest(BaseModel):
    urls: List[str] = Field(default_factory=list)



