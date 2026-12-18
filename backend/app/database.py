import json
import sqlite3
import threading
import uuid
import hashlib
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import httpx

from .config import DB_PATH, STORAGE_DIR, settings


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def pack_preferences_metadata(data: Dict[str, Any]) -> Dict[str, Any]:
    """Packs extended preference fields cleanly into additional_requirements without requiring schema changes."""
    out = dict(data or {})
    industries = [str(x).strip() for x in (out.pop("preferred_industries", []) or []) if str(x).strip()]
    work_modes = [str(x).strip() for x in (out.pop("work_modes", []) or []) if str(x).strip()]
    employment_types = [str(x).strip() for x in (out.pop("employment_types", []) or []) if str(x).strip()]
    salary_min = str(out.pop("salary_min", "") or "").strip()
    salary_max = str(out.pop("salary_max", "") or "").strip()

    if work_modes and (not out.get("work_mode") or out.get("work_mode") == "any"):
        out["work_mode"] = work_modes[0].lower() if len(work_modes) == 1 else "any"
    if employment_types and not out.get("employment_type"):
        out["employment_type"] = employment_types[0].lower()
    if (salary_min or salary_max) and not out.get("expected_salary"):
        out["expected_salary"] = f"{salary_min or '?'} - {salary_max or '?'}" if (salary_min and salary_max) else (salary_min or salary_max)

    raw_add = str(out.get("additional_requirements") or "")
    prefixes = ("[INDUSTRIES]:", "[WORK_MODES]:", "[EMPLOYMENT_TYPES]:", "[SALARY_MIN]:", "[SALARY_MAX]:")
    clean_lines = [ln for ln in raw_add.splitlines() if ln.strip() and not any(ln.startswith(p) for p in prefixes)]

    if industries:
        clean_lines.append(f"[INDUSTRIES]: {', '.join(industries)}")
    if work_modes:
        clean_lines.append(f"[WORK_MODES]: {', '.join(work_modes)}")
    if employment_types:
        clean_lines.append(f"[EMPLOYMENT_TYPES]: {', '.join(employment_types)}")
    if salary_min:
        clean_lines.append(f"[SALARY_MIN]: {salary_min}")
    if salary_max:
        clean_lines.append(f"[SALARY_MAX]: {salary_max}")

    out["additional_requirements"] = "\n".join(clean_lines).strip()
    return out


def unpack_preferences(prefs: Dict[str, Any]) -> Dict[str, Any]:
    """Unpacks extended preference metadata consistently across API routes, job hunter, and job matcher."""
    out = dict(prefs or {})
    add_req = out.get("additional_requirements") or ""
    industries: List[str] = []
    work_modes: List[str] = []
    employment_types: List[str] = []
    salary_min = ""
    salary_max = ""
    clean_lines: List[str] = []
    for line in add_req.splitlines():
        if line.startswith("[INDUSTRIES]:"):
            industries = [x.strip() for x in line[len("[INDUSTRIES]:"):].split(",") if x.strip()]
        elif line.startswith("[WORK_MODES]:"):
            work_modes = [x.strip() for x in line[len("[WORK_MODES]:"):].split(",") if x.strip()]
        elif line.startswith("[EMPLOYMENT_TYPES]:"):
            employment_types = [x.strip() for x in line[len("[EMPLOYMENT_TYPES]:"):].split(",") if x.strip()]
        elif line.startswith("[SALARY_MIN]:"):
            salary_min = line[len("[SALARY_MIN]:"):].strip()
        elif line.startswith("[SALARY_MAX]:"):
            salary_max = line[len("[SALARY_MAX]:"):].strip()
        else:
            clean_lines.append(line)

    if not work_modes and out.get("work_mode") and out.get("work_mode") != "any":
        work_modes = [str(out["work_mode"])]
    if not employment_types and out.get("employment_type"):
        employment_types = [str(out["employment_type"])]

    out["preferred_industries"] = industries
    out["work_modes"] = work_modes
    out["employment_types"] = employment_types
    out["salary_min"] = salary_min
    out["salary_max"] = salary_max
    out["additional_requirements"] = "\n".join(clean_lines).strip()
    return out


def merge_effective_preferences(
    account_prefs: Optional[Dict[str, Any]],
    conv_prefs: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Returns effective user preferences, guaranteeing newly saved account preferences
    are never overwritten by stale per-conversation preference snapshots.
    """
    has_acc = bool(account_prefs and (account_prefs.get("target_roles") or account_prefs.get("preferred_locations") or account_prefs.get("updated_at") or account_prefs.get("additional_requirements") or account_prefs.get("experience_level")))
    has_conv = bool(conv_prefs and (conv_prefs.get("target_roles") or conv_prefs.get("preferred_locations") or conv_prefs.get("updated_at") or conv_prefs.get("additional_requirements") or conv_prefs.get("experience_level")))
    if not has_acc and not has_conv:
        return {}
    acc = unpack_preferences(account_prefs or {})
    conv = unpack_preferences(conv_prefs or {})
    if not has_conv:
        return acc
    if not has_acc:
        return conv
    acc_ts = str(acc.get("updated_at") or "")
    conv_ts = str(conv.get("updated_at") or "")
    if conv_ts > acc_ts:
        return conv
    return acc


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if "$" not in stored:
        return False
    salt, expected = stored.split("$", 1)
    return secrets.compare_digest(hash_password(password, salt), f"{salt}${expected}")


class DatabaseService:
    """
    Unified persistence layer:
    - Primary production backend: Supabase PostgreSQL (PostgREST) + Supabase Storage ('resumes' bucket).
    - Development/test local mode: SQLite + local disk ONLY when APP_ENV != 'production' and Supabase is not configured.
    - Never silently falls back to SQLite when APP_ENV == 'production'.
    """

    def __init__(self) -> None:
        if not settings.supabase_configured and not settings.is_production:
            self._init_sqlite()
        self._thread_local = threading.local()

    @property
    def _http(self) -> httpx.Client:
        """Return a per-thread httpx.Client so thread-pooled workers never share connection pools."""
        client = getattr(self._thread_local, "http", None)
        if client is None or client.is_closed:
            client = httpx.Client(timeout=15.0)
            self._thread_local.http = client
        return client

    def _ensure_mode(self) -> str:
        if settings.supabase_configured:
            return "supabase"
        if settings.is_production:
            raise RuntimeError(
                "Supabase is not configured. In production (APP_ENV=production), "
                "SUPABASE_URL, SUPABASE_ANON_KEY, and SUPABASE_SERVICE_ROLE_KEY are required."
            )
        return "local_sqlite"

    @property
    def active_mode(self) -> str:
        if settings.supabase_configured:
            return "supabase"
        if settings.is_production:
            return "misconfigured_production"
        return "local_sqlite"

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_sqlite(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                create table if not exists local_users (
                    id text primary key,
                    email text unique not null,
                    password_hash text not null,
                    full_name text default '',
                    created_at text not null
                );
                create table if not exists profiles (
                    id text primary key,
                    email text default '',
                    full_name text default '',
                    phone text default '',
                    location text default '',
                    linkedin_url text default '',
                    github_url text default '',
                    portfolio_url text default '',
                    headline text default '',
                    summary text default '',
                    skills text default '[]',
                    experience text default '[]',
                    education text default '[]',
                    projects text default '[]',
                    certifications text default '[]',
                    updated_at text
                );
                create table if not exists job_preferences (
                    id text primary key,
                    user_id text unique not null,
                    target_roles text default '[]',
                    skills text default '[]',
                    preferred_locations text default '[]',
                    experience_level text default 'entry',
                    expected_salary text default '',
                    work_mode text default 'any',
                    employment_type text default 'full-time',
                    additional_requirements text default '',
                    updated_at text
                );
                create table if not exists jobs (
                    id text primary key,
                    user_id text not null,
                    external_id text not null,
                    title text not null,
                    company text not null,
                    location text default '',
                    work_mode text default '',
                    employment_type text default '',
                    salary text default '',
                    experience_required text default '',
                    posted_date text default '',
                    source text not null,
                    application_url text not null,
                    description text default '',
                    required_skills text default '[]',
                    is_duplicate integer default 0,
                    is_expired integer default 0,
                    selected integer default 0,
                    match_score integer default 0,
                    match_category text default 'Potential Match',
                    match_breakdown text default '{}',
                    why_suitable text default '',
                    matching_skills text default '[]',
                    missing_skills text default '[]',
                    potential_concerns text default '[]',
                    application_status text default 'Discovered',
                    status_history text default '[]',
                    notes text default '',
                    discovered_at text,
                    updated_at text,
                    unique(user_id, external_id)
                );
                create table if not exists resumes (
                    id text primary key,
                    user_id text not null,
                    job_id text,
                    parent_resume_id text,
                    is_original integer default 0,
                    version integer default 1,
                    title text default '',
                    file_name text not null,
                    file_type text not null,
                    original_storage_path text default '',
                    customized_docx_path text default '',
                    customized_pdf_path text default '',
                    extracted_text text default '',
                    structured_data text default '{}',
                    changes_summary text default '[]',
                    ats_keywords_matched text default '[]',
                    status text default 'uploaded',
                    created_at text,
                    updated_at text
                );
                create table if not exists companies (
                    id text primary key,
                    user_id text not null,
                    name text not null,
                    website text default '',
                    industry text default '',
                    overview text default '',
                    products_services text default '',
                    engineering_team_info text default '',
                    tech_stack text default '[]',
                    recent_news text default '[]',
                    source_urls text default '[]',
                    researched_at text,
                    unique(user_id, name)
                );
                create table if not exists referral_contacts (
                    id text primary key,
                    user_id text not null,
                    company_id text,
                    job_id text,
                    name text not null,
                    designation text default '',
                    company text not null,
                    department text default '',
                    linkedin_url text default '',
                    email text default '',
                    email_verification_status text default 'not_found',
                    relevance_reason text default '',
                    source_url text default '',
                    approval_status text default 'pending',
                    created_at text
                );
                create table if not exists outreach_messages (
                    id text primary key,
                    user_id text not null,
                    job_id text,
                    contact_id text,
                    resume_id text,
                    email_subject text default '',
                    email_body text default '',
                    linkedin_connection_note text default '',
                    linkedin_referral_message text default '',
                    follow_up_message text default '',
                    gmail_draft_id text default '',
                    gmail_message_id text default '',
                    status text default 'Drafted',
                    follow_up_date text default '',
                    created_at text,
                    updated_at text
                );
                create table if not exists interview_sessions (
                    id text primary key,
                    user_id text not null,
                    job_id text,
                    mode text default 'prep_kit',
                    prep_kit text default '{}',
                    messages text default '[]',
                    average_score real default 0,
                    created_at text,
                    updated_at text
                );
                create table if not exists agent_activities (
                    id text primary key,
                    user_id text not null,
                    agent_name text not null,
                    command text default '',
                    status text default 'running',
                    progress integer default 0,
                    summary text default '',
                    details text default '{}',
                    started_at text,
                    completed_at text
                );
                create table if not exists chat_messages (
                    id text primary key,
                    user_id text not null,
                    role text not null,
                    content text not null,
                    metadata text default '{}',
                    created_at text
                );
                create table if not exists saved_searches (
                    id text primary key,
                    user_id text not null,
                    query text not null,
                    filters text default '{}',
                    source_status text default '{}',
                    results_count integer default 0,
                    created_at text
                );
                create table if not exists notifications (
                    id text primary key,
                    user_id text not null,
                    title text not null,
                    message text not null,
                    kind text default 'info',
                    read integer default 0,
                    action_url text default '',
                    created_at text
                );
                create table if not exists conversations (
                    id text primary key,
                    user_id text not null,
                    title text not null default 'New Job Search',
                    resume_id text default '',
                    preferences text default '{}',
                    workflow_state text default '{}',
                    created_at text,
                    updated_at text
                );
                create table if not exists user_settings (
                    user_id text primary key,
                    gemini_api_key text default '',
                    gemini_model text default '',
                    groq_api_key text default '',
                    groq_model text default 'llama-3.3-70b-versatile',
                    supabase_url text default '',
                    supabase_anon_key text default '',
                    supabase_service_role_key text default '',
                    google_client_id text default '',
                    google_client_secret text default '',
                    gmail_tokens text default '{}',
                    gmail_email text default '',
                    updated_at text
                );
                """
            )

    JSON_FIELDS = {
        "skills", "experience", "education", "projects", "certifications",
        "target_roles", "preferred_locations", "required_skills", "match_breakdown",
        "matching_skills", "missing_skills", "potential_concerns", "status_history",
        "structured_data", "changes_summary", "ats_keywords_matched", "tech_stack",
        "recent_news", "source_urls", "prep_kit", "messages", "details", "metadata",
        "filters", "source_status", "gmail_tokens", "preferences", "workflow_state",
    }
    BOOL_FIELDS = {"is_duplicate", "is_expired", "selected", "is_original", "read"}

    SUPABASE_USER_SETTINGS_COLS = {
        "user_id", "gemini_api_key", "gemini_model", "groq_api_key", "groq_model",
        "google_client_id", "google_client_secret", "gmail_tokens", "gmail_email", "updated_at",
    }

    def _serialize_sqlite(self, data: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, v in data.items():
            if k in self.JSON_FIELDS and not isinstance(v, str):
                out[k] = json.dumps(v)
            elif k in self.BOOL_FIELDS:
                out[k] = 1 if v else 0
            else:
                out[k] = v
        return out

    def _deserialize_row(self, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        d = dict(row)
        for k in self.JSON_FIELDS:
            if k in d and isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except Exception:
                    pass
        for k in self.BOOL_FIELDS:
            if k in d:
                d[k] = bool(d[k])
        return d

    def get_effective_supabase(self, user_id: Optional[str] = None) -> Dict[str, str]:
        url = settings.SUPABASE_URL
        anon = settings.SUPABASE_ANON_KEY
        srv = settings.SUPABASE_SERVICE_ROLE_KEY
        if user_id and not settings.supabase_configured:
            s = self.get_user_settings_raw(user_id)
            if s:
                url = s.get("supabase_url") or url
                anon = s.get("supabase_anon_key") or anon
                srv = s.get("supabase_service_role_key") or srv
        return {"url": url.rstrip("/"), "anon_key": anon, "service_key": srv}

    def _sb_headers(self, prefer: str = "return=representation") -> Dict[str, str]:
        return {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json",
            "Prefer": prefer,
        }

    def _sb_clean_payload(self, table: str, data: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(data)
        if table == "user_settings":
            payload = {k: v for k, v in payload.items() if k in self.SUPABASE_USER_SETTINGS_COLS}
        return payload

    # ---------- CRUD Operations ----------
    def _sb_select_params(
        self,
        table: str,
        user_id: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
        order_by: Optional[str] = None,
        desc: bool = True,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> Dict[str, str]:
        params: Dict[str, str] = {"select": "*"}
        if user_id is not None:
            col = "id" if table == "profiles" else "user_id"
            params[col] = f"eq.{user_id}"
        if filters:
            for k, v in filters.items():
                val = str(v).lower() if isinstance(v, bool) else str(v)
                params[k] = f"eq.{val}"
        if order_by:
            params["order"] = f"{order_by}.{'desc' if desc else 'asc'}"
        if limit is not None and limit > 0:
            params["limit"] = str(limit)
            if offset > 0:
                params["offset"] = str(offset)
        return params

    def select_all(
        self,
        table: str,
        user_id: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
        order_by: Optional[str] = None,
        desc: bool = True,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        mode = self._ensure_mode()
        if mode == "supabase":
            params = self._sb_select_params(
                table,
                user_id=user_id,
                filters=filters,
                order_by=order_by,
                desc=desc,
                limit=limit,
                offset=offset,
            )
            r = self._http.get(
                f"{settings.SUPABASE_URL}/rest/v1/{table}",
                headers=self._sb_headers(),
                params=params,
            )
            r.raise_for_status()
            return [self._deserialize_row(item) for item in r.json()]  # type: ignore

        clauses = []
        sql_params: List[Any] = []
        if user_id is not None:
            col = "id" if table == "profiles" else "user_id"
            clauses.append(f"{col} = ?")
            sql_params.append(user_id)
        if filters:
            for k, v in filters.items():
                clauses.append(f"{k} = ?")
                sql_params.append(1 if (k in self.BOOL_FIELDS and isinstance(v, bool)) else v)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = f"ORDER BY {order_by} {'DESC' if desc else 'ASC'}" if order_by else ""
        lim_sql = ""
        if limit is not None and limit > 0:
            lim_sql = f" LIMIT {int(limit)} OFFSET {max(0, int(offset))}"
        sql = f"SELECT * FROM {table} {where} {order}{lim_sql}"
        with self._conn() as conn:
            rows = conn.execute(sql, sql_params).fetchall()
        return [self._deserialize_row(dict(r)) for r in rows if r is not None]  # type: ignore

    def select_one(self, table: str, **filters: Any) -> Optional[Dict[str, Any]]:
        mode = self._ensure_mode()
        if mode == "supabase":
            params: Dict[str, str] = {"select": "*", "limit": "1"}
            for k, v in filters.items():
                val = str(v).lower() if isinstance(v, bool) else str(v)
                params[k] = f"eq.{val}"
            r = self._http.get(
                f"{settings.SUPABASE_URL}/rest/v1/{table}",
                headers=self._sb_headers(),
                params=params,
            )
            r.raise_for_status()
            rows = r.json()
            return self._deserialize_row(rows[0]) if rows else None

        clauses = [f"{k} = ?" for k in filters.keys()]
        params_list = [1 if (k in self.BOOL_FIELDS and isinstance(v, bool)) else v for k, v in filters.items()]
        sql = f"SELECT * FROM {table} WHERE {' AND '.join(clauses)} LIMIT 1"
        with self._conn() as conn:
            row = conn.execute(sql, params_list).fetchone()
        return self._deserialize_row(dict(row)) if row else None

    def upsert(self, table: str, data: Dict[str, Any], conflict_cols: List[str] = None) -> Dict[str, Any]:
        mode = self._ensure_mode()
        conflict_cols = conflict_cols or ["id"]

        if mode == "supabase":
            payload = self._sb_clean_payload(table, data)
            # Never send or generate a synthetic `id` when resolving conflict on non-id columns
            # (e.g. user_id,external_id on jobs, or user_id,name on companies); otherwise
            # Postgres ON CONFLICT DO UPDATE tries to overwrite existing `id` and throws 409 FK violations.
            if "id" not in conflict_cols:
                payload.pop("id", None)
            elif "id" not in payload and table not in ("profiles", "user_settings"):
                payload["id"] = str(uuid.uuid4())
            on_conflict = ",".join(conflict_cols)
            r = self._http.post(
                f"{settings.SUPABASE_URL}/rest/v1/{table}",
                params={"on_conflict": on_conflict},
                headers=self._sb_headers("resolution=merge-duplicates,return=representation"),
                json=payload,
            )
            r.raise_for_status()
            rows = r.json()
            return self._deserialize_row(rows[0]) if rows else payload

        local_data = dict(data)
        if "id" not in local_data and table not in ("profiles", "user_settings"):
            local_data["id"] = str(uuid.uuid4())
        ser = self._serialize_sqlite(local_data)
        cols = list(ser.keys())
        placeholders = ", ".join(["?"] * len(cols))
        updates = ", ".join([f"{c} = excluded.{c}" for c in cols if c not in conflict_cols and c != "id"])
        conflict = ", ".join(conflict_cols)
        if updates:
            sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) ON CONFLICT({conflict}) DO UPDATE SET {updates}"
        else:
            sql = f"INSERT OR IGNORE INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
        with self._conn() as conn:
            conn.execute(sql, [ser[c] for c in cols])
            conn.commit()
        where = {c: ser[c] for c in conflict_cols if c in ser}
        return self.select_one(table, **where) or local_data

    def update_by_id(self, table: str, record_id: str, user_id: str, updates: Dict[str, Any], id_col: str = "id") -> Optional[Dict[str, Any]]:
        mode = self._ensure_mode()
        if mode == "supabase":
            payload = self._sb_clean_payload(table, updates)
            if not payload:
                return self.select_one(table, **{id_col: record_id})
            owner_col = "id" if table == "profiles" else "user_id"
            r = self._http.patch(
                f"{settings.SUPABASE_URL}/rest/v1/{table}",
                params={id_col: f"eq.{record_id}", owner_col: f"eq.{user_id}"},
                headers=self._sb_headers("return=representation"),
                json=payload,
            )
            r.raise_for_status()
            rows = r.json()
            return self._deserialize_row(rows[0]) if rows else None

        ser = self._serialize_sqlite(updates)
        if not ser:
            return self.select_one(table, **{id_col: record_id})
        assigns = ", ".join([f"{k} = ?" for k in ser.keys()])
        owner_col = "id" if table == "profiles" else "user_id"
        sql = f"UPDATE {table} SET {assigns} WHERE {id_col} = ? AND {owner_col} = ?"
        with self._conn() as conn:
            conn.execute(sql, [*ser.values(), record_id, user_id])
            conn.commit()
        return self.select_one(table, **{id_col: record_id})

    def delete_by_id(self, table: str, record_id: str, user_id: str) -> bool:
        mode = self._ensure_mode()
        owner_col = "id" if table == "profiles" else "user_id"
        if mode == "supabase":
            r = self._http.delete(
                f"{settings.SUPABASE_URL}/rest/v1/{table}",
                params={"id": f"eq.{record_id}", owner_col: f"eq.{user_id}"},
                headers=self._sb_headers("return=representation"),
            )
            r.raise_for_status()
            return len(r.json()) > 0

        with self._conn() as conn:
            cur = conn.execute(f"DELETE FROM {table} WHERE id = ? AND {owner_col} = ?", (record_id, user_id))
            conn.commit()
            return cur.rowcount > 0

    async def aselect_all(
        self,
        aclient: httpx.AsyncClient,
        table: str,
        user_id: Optional[str] = None,
        filters: Optional[Dict[str, Any]] = None,
        order_by: Optional[str] = None,
        desc: bool = True,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Async counterpart to select_all using a caller-owned httpx.AsyncClient."""
        mode = self._ensure_mode()
        if mode != "supabase":
            return self.select_all(
                table,
                user_id=user_id,
                filters=filters,
                order_by=order_by,
                desc=desc,
                limit=limit,
                offset=offset,
            )
        params = self._sb_select_params(
            table,
            user_id=user_id,
            filters=filters,
            order_by=order_by,
            desc=desc,
            limit=limit,
            offset=offset,
        )
        r = await aclient.get(
            f"{settings.SUPABASE_URL}/rest/v1/{table}",
            headers=self._sb_headers(),
            params=params,
        )
        r.raise_for_status()
        return [self._deserialize_row(item) for item in r.json()]  # type: ignore

    async def aselect_one(
        self,
        aclient: httpx.AsyncClient,
        table: str,
        **filters: Any,
    ) -> Optional[Dict[str, Any]]:
        """Async counterpart to select_one using a caller-owned httpx.AsyncClient."""
        mode = self._ensure_mode()
        if mode != "supabase":
            return self.select_one(table, **filters)
        params: Dict[str, str] = {"select": "*", "limit": "1"}
        for k, v in filters.items():
            val = str(v).lower() if isinstance(v, bool) else str(v)
            params[k] = f"eq.{val}"
        r = await aclient.get(
            f"{settings.SUPABASE_URL}/rest/v1/{table}",
            headers=self._sb_headers(),
            params=params,
        )
        r.raise_for_status()
        rows = r.json()
        return self._deserialize_row(rows[0]) if rows else None

    def _default_user_settings_row(self, user_id: str) -> Dict[str, Any]:
        return {
            "user_id": user_id,
            "gemini_api_key": "",
            "gemini_model": "",
            "groq_api_key": "",
            "groq_model": "llama-3.3-70b-versatile",
            "supabase_url": "",
            "supabase_anon_key": "",
            "supabase_service_role_key": "",
            "google_client_id": "",
            "google_client_secret": "",
            "gmail_tokens": {},
            "gmail_email": "",
        }

    # ---------- Domain Helpers ----------
    def get_user_settings_raw(self, user_id: str) -> Dict[str, Any]:
        row = self.select_one("user_settings", user_id=user_id)
        return row if row else self._default_user_settings_row(user_id)

    async def aget_user_settings_raw(self, aclient: httpx.AsyncClient, user_id: str) -> Dict[str, Any]:
        """Async counterpart to get_user_settings_raw using a caller-owned httpx.AsyncClient."""
        row = await self.aselect_one(aclient, "user_settings", user_id=user_id)
        return row if row else self._default_user_settings_row(user_id)

    # ---------- File Storage (Supabase Storage 'resumes' bucket OR local disk) ----------
    def save_file_bytes(self, user_id: str, rel_path: str, content: bytes) -> str:
        mode = self._ensure_mode()
        clean_rel = rel_path.lstrip("/")
        if mode == "supabase":
            object_path = f"{user_id}/{clean_rel}"
            ctype = (
                "application/pdf"
                if clean_rel.endswith(".pdf")
                else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            )
            r = self._http.post(
                f"{settings.SUPABASE_URL}/storage/v1/object/resumes/{object_path}",
                headers={
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                    "Content-Type": ctype,
                    "x-upsert": "true",
                },
                content=content,
            )
            r.raise_for_status()
            return f"sb://{object_path}"

        user_dir = STORAGE_DIR / user_id
        target = user_dir / clean_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return str(target)

    def read_file_bytes(self, path_str: str) -> Optional[bytes]:
        if not path_str:
            return None
        if path_str.startswith("sb://"):
            if not settings.supabase_configured:
                return None
            object_path = path_str[len("sb://"):]
            r = self._http.get(
                f"{settings.SUPABASE_URL}/storage/v1/object/resumes/{object_path}",
                headers={
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                },
            )
            if r.status_code == 200:
                return r.content
            return None

        p = Path(path_str)
        if p.exists() and p.is_file():
            return p.read_bytes()
        return None

    def delete_file_bytes(self, path_str: str) -> bool:
        if not path_str:
            return False
        if path_str.startswith("sb://"):
            if not settings.supabase_configured:
                return False
            object_path = path_str[len("sb://"):]
            r = self._http.delete(
                f"{settings.SUPABASE_URL}/storage/v1/object/resumes/{object_path}",
                headers={
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                },
            )
            return r.status_code in (200, 204)

        p = Path(path_str)
        if p.exists() and p.is_file():
            p.unlink()
            return True
        return False

    def verify_file_exists(self, path_str: str) -> bool:
        if not path_str:
            return False
        if path_str.startswith("sb://"):
            if not settings.supabase_configured:
                return False
            object_path = path_str[len("sb://"):]
            r = self._http.head(
                f"{settings.SUPABASE_URL}/storage/v1/object/resumes/{object_path}",
                headers={
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                },
            )
            if r.status_code == 200:
                return True
            # Some Supabase Storage versions only support GET for object existence
            r2 = self._http.get(
                f"{settings.SUPABASE_URL}/storage/v1/object/resumes/{object_path}",
                headers={
                    "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                    "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                    "Range": "bytes=0-0",
                },
            )
            return r2.status_code in (200, 206)

        p = Path(path_str)
        return p.exists() and p.is_file() and p.stat().st_size > 0

    # ---------- Independent Conversations (Native Table OR Safe Saved-Searches Backing) ----------
    def _has_native_conversations(self) -> bool:
        mode = self._ensure_mode()
        if mode != "supabase":
            return True
        if getattr(self, "_native_conv_cached", None) is not None:
            return bool(self._native_conv_cached)
        try:
            r = self._http.get(
                f"{settings.SUPABASE_URL}/rest/v1/conversations",
                headers=self._sb_headers(),
                params={"select": "id", "limit": "1"},
            )
            self._native_conv_cached = r.status_code == 200
        except Exception:
            self._native_conv_cached = False
        return bool(self._native_conv_cached)

    @staticmethod
    def default_workflow_state() -> Dict[str, Any]:
        return {
            "resume_id": "",
            "preferences": {},
            "analysis": None,
            "job_ids": [],
            "shortlisted_job_ids": [],
            "company_ids": [],
            "contact_ids": [],
            "approved_contact_ids": [],
            "rejected_contact_ids": [],
            "customized_resume_ids": [],
            "outreach_ids": [],
            "interview_ids": [],
            "search_sessions": [],
        }

    def create_conversation(self, user_id: str, title: str = "New Job Search", resume_id: str = "") -> Dict[str, Any]:
        now = utc_now()
        cid = str(uuid.uuid4())
        wf_state = self.default_workflow_state()
        if resume_id:
            wf_state["resume_id"] = resume_id
        conv_obj = {
            "id": cid,
            "user_id": user_id,
            "title": title.strip() or "New Job Search",
            "resume_id": resume_id or None,
            "preferences": {},
            "workflow_state": wf_state,
            "created_at": now,
            "updated_at": now,
        }
        if self._has_native_conversations():
            row = dict(conv_obj)
            if self._ensure_mode() != "supabase" and row["resume_id"] is None:
                row["resume_id"] = ""
            saved = self.upsert("conversations", row)
            return saved
        self.upsert(
            "saved_searches",
            {
                "id": cid,
                "user_id": user_id,
                "query": "__CONV__",
                "filters": conv_obj,
                "source_status": {},
                "results_count": 0,
                "created_at": now,
            },
        )
        return conv_obj

    def list_conversations(
        self,
        user_id: str,
        q: str = "",
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        if self._has_native_conversations():
            if q.strip():
                convs = self.select_all("conversations", user_id=user_id, order_by="updated_at", desc=True)
                ql = q.strip().lower()
                convs = [c for c in convs if ql in (c.get("title") or "").lower()]
                if limit is not None and limit > 0:
                    return convs[max(0, offset) : max(0, offset) + limit]
                return convs
            return self.select_all(
                "conversations",
                user_id=user_id,
                order_by="updated_at",
                desc=True,
                limit=limit,
                offset=offset,
            )
        rows = self.select_all("saved_searches", user_id=user_id, filters={"query": "__CONV__"}, order_by="created_at")
        convs = [dict(r["filters"]) for r in rows if isinstance(r.get("filters"), dict) and r["filters"].get("id")]
        convs.sort(key=lambda x: x.get("updated_at") or x.get("created_at") or "", reverse=True)
        if q.strip():
            ql = q.strip().lower()
            convs = [c for c in convs if ql in (c.get("title") or "").lower()]
        if limit is not None and limit > 0:
            return convs[max(0, offset) : max(0, offset) + limit]
        return convs

    def get_conversation(self, user_id: str, conv_id: str) -> Optional[Dict[str, Any]]:
        if not conv_id:
            return None
        if self._has_native_conversations():
            return self.select_one("conversations", id=conv_id, user_id=user_id)
        row = self.select_one("saved_searches", id=conv_id, user_id=user_id, query="__CONV__")
        if row and isinstance(row.get("filters"), dict):
            return dict(row["filters"])
        for r in self.select_all("saved_searches", user_id=user_id, filters={"query": "__CONV__"}):
            if isinstance(r.get("filters"), dict) and r["filters"].get("id") == conv_id:
                f = dict(r["filters"])
                f["_row_id"] = r["id"]
                return f
        return None

    def update_conversation(self, user_id: str, conv_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_conversation(user_id, conv_id)
        if not existing:
            return None
        row_id = existing.pop("_row_id", None) or conv_id
        merged = {**existing, **updates, "updated_at": utc_now()}
        merged.pop("_row_id", None)
        if "workflow_state" in updates and isinstance(updates["workflow_state"], dict):
            wf = {**self.default_workflow_state(), **(existing.get("workflow_state") or {}), **updates["workflow_state"]}
            merged["workflow_state"] = wf
        if self._has_native_conversations():
            payload = {
                "title": merged.get("title", "New Job Search"),
                "resume_id": merged.get("resume_id") or ("" if self._ensure_mode() != "supabase" else None),
                "preferences": merged.get("preferences") or {},
                "workflow_state": merged.get("workflow_state") or self.default_workflow_state(),
                "updated_at": merged["updated_at"],
            }
            return self.update_by_id("conversations", conv_id, user_id, payload) or merged
        self.update_by_id(
            "saved_searches",
            row_id,
            user_id,
            {"filters": merged, "results_count": len((merged.get("workflow_state") or {}).get("job_ids") or [])},
        )
        return merged

    def append_conv_state_ids(self, user_id: str, conv_id: str, field: str, new_ids: List[str]) -> Optional[Dict[str, Any]]:
        if not conv_id or not new_ids:
            return None
        conv = self.get_conversation(user_id, conv_id)
        if not conv:
            return None
        wf = {**self.default_workflow_state(), **(conv.get("workflow_state") or {})}
        cur = list(wf.get(field) or [])
        for nid in new_ids:
            if nid and nid not in cur:
                cur.append(nid)
        wf[field] = cur
        return self.update_conversation(user_id, conv_id, {"workflow_state": wf})

    def remove_conv_state_ids(self, user_id: str, conv_id: str, field: str, rem_ids: List[str]) -> Optional[Dict[str, Any]]:
        if not conv_id or not rem_ids:
            return None
        conv = self.get_conversation(user_id, conv_id)
        if not conv:
            return None
        wf = {**self.default_workflow_state(), **(conv.get("workflow_state") or {})}
        rem_set = set(rem_ids)
        wf[field] = [x for x in (wf.get(field) or []) if x not in rem_set]
        return self.update_conversation(user_id, conv_id, {"workflow_state": wf})

    def delete_conversation(self, user_id: str, conv_id: str) -> bool:
        conv = self.get_conversation(user_id, conv_id)
        if not conv:
            return False
        # Delete conversation chat messages safely (metadata.conversation_id == conv_id)
        msgs = self.select_all("chat_messages", user_id=user_id)
        for m in msgs:
            meta = m.get("metadata") or {}
            if isinstance(meta, dict) and meta.get("conversation_id") == conv_id:
                self.delete_by_id("chat_messages", m["id"], user_id)

        # Clean up customized resumes / outreach / interview sessions exclusive to this conversation
        # NEVER delete original resumes shared across conversations
        all_convs = [c for c in self.list_conversations(user_id) if c.get("id") != conv_id]
        shared_cust_ids = set()
        shared_outreach_ids = set()
        shared_interview_ids = set()
        for other in all_convs:
            owf = other.get("workflow_state") or {}
            shared_cust_ids.update(owf.get("customized_resume_ids") or [])
            shared_outreach_ids.update(owf.get("outreach_ids") or [])
            shared_interview_ids.update(owf.get("interview_ids") or [])

        wf = conv.get("workflow_state") or {}
        for oid in wf.get("outreach_ids") or []:
            if oid not in shared_outreach_ids:
                self.delete_by_id("outreach_messages", oid, user_id)
        for iid in wf.get("interview_ids") or []:
            if iid not in shared_interview_ids:
                self.delete_by_id("interview_sessions", iid, user_id)
        for rid in wf.get("customized_resume_ids") or []:
            if rid not in shared_cust_ids:
                r = self.select_one("resumes", id=rid, user_id=user_id)
                if r and not r.get("is_original"):
                    for pk in ("customized_docx_path", "customized_pdf_path"):
                        if r.get(pk):
                            self.delete_file_bytes(r[pk])
                    self.delete_by_id("resumes", rid, user_id)

        row_id = conv.get("_row_id") or conv_id
        if self._has_native_conversations():
            return self.delete_by_id("conversations", conv_id, user_id)
        return self.delete_by_id("saved_searches", row_id, user_id)


db = DatabaseService()
