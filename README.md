# CareerPilot AI — Personal Multi-Agent Job Hunting Team

CareerPilot AI is a full-stack, multi-agent career automation platform built for real daily job hunting. It pairs a **Next.js + TypeScript + Tailwind CSS** SaaS dashboard with a **FastAPI (Python)** multi-agent backend, **Supabase** (PostgreSQL + Auth + Private Storage), and **free-tier Google Gemini** (with optional **Groq** backup).

---

## Multi-Agent Architecture

- **Master Orchestrator (`@CareerPilot`)** — Understands natural language commands, reads your saved profile & preferences, delegates tasks to specialized agents, tracks execution progress, and notifies you when review/approval is needed.
- **Agent 1: Job Hunter** — Searches accessible public job platforms and APIs (`LinkedIn Jobs` public guest feed, `Remotive`, `Arbeitnow`, `Himalayas`, `Greenhouse Career Pages`, `Company Career Pages`, `Internshala`), flags duplicates and expired listings, and reports honest connection statuses with direct pre-filled links for anti-bot/login-protected platforms (`The Muse`, `Indeed`, `Naukri.com`, `Wellfound`, `Foundit`). Never bypasses protections or invents listings.
- **Agent 2: Job Matcher** — Scores every job 0–100 against your uploaded resume & preferences (Skills 35%, Experience 20%, Projects 15%, Education 10%, Location/Work Mode 10%, Other 10%).
- **Agent 3: Company & Referral Researcher** — Researches company overview, products, engineering team, and tech stack from public sources (Wikipedia, GitHub, web search) and discovers relevant engineers, tech leads, engineering managers, and recruiters without ever inventing email addresses.
- **Agent 4: Resume Studio** — Parses uploaded PDF/DOCX resumes, preserves original DOCX template styles/fonts/margins, tailors summary/skills/project phrasing truthfully (zero fabricated experience, skills, or stats), maintains version history, and generates downloadable **PDF** and **DOCX** files.
- **Agent 5: Email & LinkedIn Outreach** — Generates natural referral emails, LinkedIn connection requests, LinkedIn DMs, and follow-ups. Creates Gmail drafts via OAuth2 (attaching your tailored PDF resume) and **never sends emails without explicit user confirmation**.
- **Agent 6: Interview Coach** — Generates personalized prep kits (Company, Role, Technical, Programming, DSA, SQL/DBMS, OOP, Projects, Scenarios, HR, Behavioral) and runs interactive 1-question-at-a-time **Technical & HR Mock Interviews** with scoring and feedback.

---

## 1. Local Development Setup

### Backend (FastAPI)
```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
- Health check: `http://localhost:8000/api/health`
- API Docs: `http://localhost:8000/docs`

### Frontend (Next.js)
```bash
cd frontend
npm install
npm run dev
```
- Open `http://localhost:3000`

> In `APP_ENV=development` (when Supabase env vars are blank), the app runs in local SQLite + local disk storage mode so you can test locally right away. In `APP_ENV=production`, Supabase is strictly required (no silent SQLite fallback).

---

## 2. Supabase Production Setup (Database, Auth & Private Storage)

1. Create a free project at [supabase.com](https://supabase.com).
2. Open **SQL Editor** in your Supabase dashboard and run the entire [supabase/schema.sql](supabase/schema.sql) file.
   - Creates all 13 tables (`profiles`, `job_preferences`, `jobs`, `resumes`, `companies`, `referral_contacts`, `outreach_messages`, `interview_sessions`, `agent_activities`, `chat_messages`, `saved_searches`, `notifications`, `user_settings`) + performance indexes.
   - Enables Row Level Security (`RLS`) so authenticated users can only read/write their own rows.
   - Blocks direct browser access on `user_settings` so API keys remain strictly server-side.
   - Creates the private `resumes` Storage bucket with per-user folder RLS (`<user_id>/...`).
3. Go to **Project Settings → API** and copy:
   - `Project URL` → `SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_URL`
   - `anon / public` key → `SUPABASE_ANON_KEY` and `NEXT_PUBLIC_SUPABASE_ANON_KEY`
   - `service_role / secret` key → `SUPABASE_SERVICE_ROLE_KEY` (**Backend ONLY — never expose in frontend**)
4. *(Optional for faster testing)* Under **Authentication → Providers → Email**, you may toggle off "Confirm email" if you want instant login without email confirmation during personal testing.

---

## 3. Free AI Model Setup (Google Gemini + Optional Groq)

- **Google Gemini (Primary Free Tier)**:
  1. Go to [Google AI Studio](https://aistudio.google.com/apikey) and create a free API key.
  2. Enter it once in **Settings → 1. AI Settings** (or set `GEMINI_API_KEY` on the backend).
  3. Click **Test Connection & Discover Models** — CareerPilot automatically picks an available free-tier Flash model and handles temporary rate limits cleanly.
- **Groq (Optional Free Backup)**:
  1. Create a free key at [Groq Console](https://console.groq.com/keys).
  2. Add it in **Settings → 1. AI Settings** (or `GROQ_API_KEY`). Used only if Gemini free-tier quota is temporarily reached.

---

## 4. Gmail OAuth2 Setup (Optional)

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and create/select a project.
2. Enable **Gmail API** (**APIs & Services → Library → Gmail API → Enable**).
3. Configure **OAuth Consent Screen** (`External`, add your Gmail address under **Test users**).
4. Create **Credentials → Create Credentials → OAuth client ID → Web application**.
5. Under **Authorized redirect URIs**, add:
   - Local: `http://localhost:8000/api/gmail/callback`
   - Production: `https://<your-render-backend>.onrender.com/api/gmail/callback`
6. Copy **Client ID** (`GOOGLE_CLIENT_ID`) and **Client Secret** (`GOOGLE_CLIENT_SECRET`) into `.env` / Render (or enter them in **Settings → 3. Gmail Connection**), then click **Connect Gmail Account**.
7. Required OAuth scopes (automatically requested): `gmail.compose`, `gmail.send`, `userinfo.email`.

---

## 5. Cloud Deployment (Render + Vercel + Supabase)

### Step A: Deploy Backend to Render
1. Push this repository to GitHub (ensure `.env` is NOT committed; only `.env.example` is tracked).
2. On [render.com](https://render.com), create a **New Web Service** (or **Blueprint** using `render.yaml`) pointing to `backend/Dockerfile`.
3. Add these exact Environment Variables in Render:
   - `APP_ENV` = `production`
   - `JWT_SECRET` = `<long random secret>`
   - `FRONTEND_URL` = `https://<your-vercel-app>.vercel.app`
   - `SUPABASE_URL` = `<your Supabase Project URL>`
   - `SUPABASE_ANON_KEY` = `<your Supabase anon key>`
   - `SUPABASE_SERVICE_ROLE_KEY` = `<your Supabase service_role key>`
   - `GEMINI_API_KEY` = `<your Google AI Studio key>` *(optional if entered in Settings)*
   - `GROQ_API_KEY` = `<optional Groq key>`
   - `GOOGLE_CLIENT_ID` = `<optional Gmail OAuth Client ID>`
   - `GOOGLE_CLIENT_SECRET` = `<optional Gmail OAuth Client Secret>`
   - `GOOGLE_REDIRECT_URI` = `https://<your-render-service>.onrender.com/api/gmail/callback`
4. Verify `https://<your-render-service>.onrender.com/api/health` returns `{"status": "ok", "database_mode": "supabase"}`.

### Step B: Deploy Frontend to Vercel
1. On [vercel.com](https://vercel.com), import your GitHub repository and set **Root Directory** to `frontend`.
2. Add these exact Environment Variables in Vercel:
   - `NEXT_PUBLIC_API_URL` = `https://<your-render-service>.onrender.com`
   - `NEXT_PUBLIC_SUPABASE_URL` = `<your Supabase Project URL>`
   - `NEXT_PUBLIC_SUPABASE_ANON_KEY` = `<your Supabase anon key>`
3. Deploy, copy your live `https://...vercel.app` URL, and verify `FRONTEND_URL` on Render matches it exactly (no trailing slash) so CORS allows requests.

---

## 6. Verification Commands

```bash
# Backend automated test suite
cd backend
python -m pytest -v

# Frontend production build
cd frontend
npm run build
```
