-- CareerPilot AI V2 Additive Migration
-- Optional enhancement for native HR Radar and V2 freshness/strategy columns.
-- Note: The backend also maintains full compatibility when run against schema.sql via JSONB metadata.

create table if not exists public.hr_radar_posts (
  id uuid primary key default uuid_generate_v4(),
  user_id uuid not null references auth.users(id) on delete cascade,
  conversation_id text default '',
  author_name text not null default '',
  designation text default '',
  company text default '',
  post_date text default '',
  post_url text default '',
  raw_text text default '',
  category text default 'Recruiter Networking',
  hiring_intent text default '',
  job_title text default '',
  required_skills jsonb default '[]'::jsonb,
  experience_requirements text default '',
  location text default '',
  contact_options jsonb default '{}'::jsonb,
  application_url text default '',
  relevance_score integer default 0,
  matching_skills jsonb default '[]'::jsonb,
  missing_skills jsonb default '[]'::jsonb,
  recommended_strategy text default '',
  recommended_actions jsonb default '[]'::jsonb,
  connection_note text default '',
  dm_draft text default '',
  email_draft text default '',
  comment_suggestion text default '',
  follow_up_strategy text default '',
  approval_status text default 'pending',
  source_name text default 'Public LinkedIn Post',
  confidence text default 'Medium',
  discovered_at timestamptz default now(),
  last_verified_at timestamptz default now()
);

alter table public.hr_radar_posts enable row level security;
drop policy if exists "hr_radar_posts_owner" on public.hr_radar_posts;
create policy "hr_radar_posts_owner" on public.hr_radar_posts
  for all using (auth.uid() = user_id) with check (auth.uid() = user_id);

alter table if exists public.jobs add column if not exists freshness_bucket text default 'Posting date unavailable';
alter table if exists public.jobs add column if not exists fresher_eligible boolean default false;
alter table if exists public.jobs add column if not exists outreach_strategy text default '';
alter table if exists public.jobs add column if not exists data_confidence text default 'Medium';

alter table if exists public.outreach_messages add column if not exists strategy_code text default '';
alter table if exists public.outreach_messages add column if not exists follow_up_stage text default 'Day 0';
alter table if exists public.outreach_messages add column if not exists last_hr_reply text default '';
alter table if exists public.outreach_messages add column if not exists reply_analysis jsonb default '{}'::jsonb;

