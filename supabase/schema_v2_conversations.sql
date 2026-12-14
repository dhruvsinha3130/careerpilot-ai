-- CareerPilot AI - Conversation & Isolated Workflow Migration (v2)
-- Run this SQL in Supabase Project -> SQL Editor to enable native relational conversation tables.
-- Note: CareerPilot automatically works seamlessly even before running this migration.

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

