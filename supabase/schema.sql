-- CareerPilot AI - Supabase Database Schema, Indexes & RLS Policies
-- Run this SQL in your Supabase Project -> SQL Editor

create extension if not exists "uuid-ossp";

-- 1. User Profiles (Resume & Personal Info)
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text,
  full_name text default '',
  phone text default '',
  location text default '',
  linkedin_url text default '',
  github_url text default '',
  portfolio_url text default '',
  headline text default '',
  summary text default '',
  skills jsonb default '[]'::jsonb,
  experience jsonb default '[]'::jsonb,
  education jsonb default '[]'::jsonb,
  projects jsonb default '[]'::jsonb,
  certifications jsonb default '[]'::jsonb,
  updated_at timestamptz default now()
);

-- 2. Job Preferences
create table if not exists public.job_preferences (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  target_roles jsonb default '[]'::jsonb,
  skills jsonb default '[]'::jsonb,
  preferred_locations jsonb default '[]'::jsonb,
  experience_level text default 'entry',
  expected_salary text default '',
  work_mode text default 'any',
  employment_type text default 'full-time',
  additional_requirements text default '',
  updated_at timestamptz default now(),
  unique(user_id)
);

-- 3. Jobs (Discovered & Matched)
create table if not exists public.jobs (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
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
  required_skills jsonb default '[]'::jsonb,
  is_duplicate boolean default false,
  is_expired boolean default false,
  selected boolean default false,
  match_score integer default 0,
  match_category text default 'Potential Match',
  match_breakdown jsonb default '{}'::jsonb,
  why_suitable text default '',
  matching_skills jsonb default '[]'::jsonb,
  missing_skills jsonb default '[]'::jsonb,
  potential_concerns jsonb default '[]'::jsonb,
  application_status text default 'Discovered',
  status_history jsonb default '[]'::jsonb,
  notes text default '',
  discovered_at timestamptz default now(),
  updated_at timestamptz default now(),
  unique(user_id, external_id)
);

-- 4. Resumes (Original & Customized Versions)
create table if not exists public.resumes (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  job_id uuid references public.jobs(id) on delete set null,
  parent_resume_id uuid references public.resumes(id) on delete set null,
  is_original boolean default false,
  version integer default 1,
  title text default '',
  file_name text not null,
  file_type text not null,
  original_storage_path text default '',
  customized_docx_path text default '',
  customized_pdf_path text default '',
  extracted_text text default '',
  structured_data jsonb default '{}'::jsonb,
  changes_summary jsonb default '[]'::jsonb,
  ats_keywords_matched jsonb default '[]'::jsonb,
  status text default 'uploaded',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

-- 5. Companies
create table if not exists public.companies (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  name text not null,
  website text default '',
  industry text default '',
  overview text default '',
  products_services text default '',
  engineering_team_info text default '',
  tech_stack jsonb default '[]'::jsonb,
  recent_news jsonb default '[]'::jsonb,
  source_urls jsonb default '[]'::jsonb,
  researched_at timestamptz default now(),
  unique(user_id, name)
);

-- 6. Referral Contacts
create table if not exists public.referral_contacts (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  company_id uuid references public.companies(id) on delete cascade,
  job_id uuid references public.jobs(id) on delete set null,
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
  created_at timestamptz default now()
);

-- 7. Outreach Messages (Email & LinkedIn)
create table if not exists public.outreach_messages (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  job_id uuid references public.jobs(id) on delete cascade,
  contact_id uuid references public.referral_contacts(id) on delete cascade,
  resume_id uuid references public.resumes(id) on delete set null,
  email_subject text default '',
  email_body text default '',
  linkedin_connection_note text default '',
  linkedin_referral_message text default '',
  follow_up_message text default '',
  gmail_draft_id text default '',
  gmail_message_id text default '',
  status text default 'Drafted',
  follow_up_date text default '',
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

-- 8. Interview Sessions
create table if not exists public.interview_sessions (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  job_id uuid references public.jobs(id) on delete cascade,
  mode text default 'prep_kit',
  prep_kit jsonb default '{}'::jsonb,
  messages jsonb default '[]'::jsonb,
  average_score float default 0,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

-- 9. Agent Activities
create table if not exists public.agent_activities (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  agent_name text not null,
  command text default '',
  status text default 'running',
  progress integer default 0,
  summary text default '',
  details jsonb default '{}'::jsonb,
  started_at timestamptz default now(),
  completed_at timestamptz
);

-- 10. Chat Messages (CareerPilot Command Console)
create table if not exists public.chat_messages (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  role text not null,
  content text not null,
  metadata jsonb default '{}'::jsonb,
  created_at timestamptz default now()
);

-- 11. Saved Searches & Notifications
create table if not exists public.saved_searches (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  query text not null,
  filters jsonb default '{}'::jsonb,
  source_status jsonb default '{}'::jsonb,
  results_count integer default 0,
  created_at timestamptz default now()
);

create table if not exists public.notifications (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  title text not null,
  message text not null,
  kind text default 'info',
  read boolean default false,
  action_url text default '',
  created_at timestamptz default now()
);

-- 12. Server-side protected user settings (NEVER exposed to browser)
create table if not exists public.user_settings (
  user_id uuid primary key references auth.users(id) on delete cascade,
  gemini_api_key text default '',
  gemini_model text default '',
  groq_api_key text default '',
  groq_model text default 'llama-3.3-70b-versatile',
  google_client_id text default '',
  google_client_secret text default '',
  gmail_tokens jsonb default '{}'::jsonb,
  gmail_email text default '',
  updated_at timestamptz default now()
);

-- Performance Indexes
create index if not exists idx_jobs_user_score on public.jobs(user_id, match_score desc);
create index if not exists idx_jobs_user_selected on public.jobs(user_id, selected);
create index if not exists idx_jobs_user_status on public.jobs(user_id, application_status);
create index if not exists idx_resumes_user_created on public.resumes(user_id, created_at desc);
create index if not exists idx_contacts_user_approval on public.referral_contacts(user_id, approval_status);
create index if not exists idx_outreach_user_created on public.outreach_messages(user_id, created_at desc);
create index if not exists idx_activities_user_started on public.agent_activities(user_id, started_at desc);
create index if not exists idx_chat_user_created on public.chat_messages(user_id, created_at asc);
create index if not exists idx_notifications_user_created on public.notifications(user_id, created_at desc);

-- Enable Row Level Security (RLS) on all 13 tables
alter table public.profiles enable row level security;
alter table public.job_preferences enable row level security;
alter table public.jobs enable row level security;
alter table public.resumes enable row level security;
alter table public.companies enable row level security;
alter table public.referral_contacts enable row level security;
alter table public.outreach_messages enable row level security;
alter table public.interview_sessions enable row level security;
alter table public.agent_activities enable row level security;
alter table public.chat_messages enable row level security;
alter table public.saved_searches enable row level security;
alter table public.notifications enable row level security;
alter table public.user_settings enable row level security;

-- Drop & recreate RLS policies idempotently so script can be re-run safely
drop policy if exists "Users manage own profile" on public.profiles;
create policy "Users manage own profile" on public.profiles for all using (auth.uid() = id) with check (auth.uid() = id);

drop policy if exists "Users manage own preferences" on public.job_preferences;
create policy "Users manage own preferences" on public.job_preferences for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own jobs" on public.jobs;
create policy "Users manage own jobs" on public.jobs for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own resumes" on public.resumes;
create policy "Users manage own resumes" on public.resumes for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own companies" on public.companies;
create policy "Users manage own companies" on public.companies for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own referral_contacts" on public.referral_contacts;
create policy "Users manage own referral_contacts" on public.referral_contacts for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own outreach_messages" on public.outreach_messages;
create policy "Users manage own outreach_messages" on public.outreach_messages for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own interview_sessions" on public.interview_sessions;
create policy "Users manage own interview_sessions" on public.interview_sessions for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own agent_activities" on public.agent_activities;
create policy "Users manage own agent_activities" on public.agent_activities for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own chat_messages" on public.chat_messages;
create policy "Users manage own chat_messages" on public.chat_messages for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own saved_searches" on public.saved_searches;
create policy "Users manage own saved_searches" on public.saved_searches for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

drop policy if exists "Users manage own notifications" on public.notifications;
create policy "Users manage own notifications" on public.notifications for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

-- Strictly deny direct browser reads/writes on user_settings (service_role bypasses RLS on backend)
drop policy if exists "Deny client read on user_settings" on public.user_settings;
drop policy if exists "Deny client write on user_settings" on public.user_settings;
create policy "Deny client read on user_settings" on public.user_settings for select using (false);
create policy "Deny client write on user_settings" on public.user_settings for all using (false);

-- Create Private Storage Bucket for Resumes
insert into storage.buckets (id, name, public)
values ('resumes', 'resumes', false)
on conflict (id) do update set public = false;

-- Storage RLS policy: users can upload, read, update, and delete ONLY inside their own `<user_id>/` folder
drop policy if exists "Users manage own resume files" on storage.objects;
create policy "Users manage own resume files"
on storage.objects for all
using (bucket_id = 'resumes' and auth.uid()::text = (storage.foldername(name))[1])
with check (bucket_id = 'resumes' and auth.uid()::text = (storage.foldername(name))[1]);

-- 13. Independent Conversations / Workflow Sessions
create table if not exists public.conversations (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  title text not null default 'New Job Search',
  resume_id uuid references public.resumes(id) on delete set null,
  preferences jsonb default '{}'::jsonb,
  workflow_state jsonb default '{}'::jsonb,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

alter table public.chat_messages add column if not exists conversation_id uuid references public.conversations(id) on delete cascade;
alter table public.saved_searches add column if not exists conversation_id uuid references public.conversations(id) on delete cascade;
alter table public.jobs add column if not exists conversation_id uuid references public.conversations(id) on delete set null;
alter table public.resumes add column if not exists conversation_id uuid references public.conversations(id) on delete set null;
alter table public.companies add column if not exists conversation_id uuid references public.conversations(id) on delete set null;
alter table public.referral_contacts add column if not exists conversation_id uuid references public.conversations(id) on delete set null;
alter table public.outreach_messages add column if not exists conversation_id uuid references public.conversations(id) on delete set null;
alter table public.interview_sessions add column if not exists conversation_id uuid references public.conversations(id) on delete set null;
alter table public.agent_activities add column if not exists conversation_id uuid references public.conversations(id) on delete set null;

create index if not exists idx_conversations_user_updated on public.conversations(user_id, updated_at desc);
create index if not exists idx_chat_messages_conv on public.chat_messages(conversation_id, created_at asc);

alter table public.conversations enable row level security;
drop policy if exists "Users manage own conversations" on public.conversations;
create policy "Users manage own conversations" on public.conversations for all using (auth.uid() = user_id) with check (auth.uid() = user_id);
