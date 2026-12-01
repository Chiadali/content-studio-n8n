-- Content Studio: Supabase setup.
-- Paste into Supabase → SQL Editor and press Run. Safe to run more than once.

-- 1. One row per run: the request and the news research behind it
create table if not exists public.content_runs (
  run_id      text primary key,
  request     text,
  topic       text,
  angle       text,
  research    text,
  sources     jsonb not null default '[]',
  created_at  timestamptz not null default now()
);

-- 2. One row per piece of content (9 per run)
create table if not exists public.content_items (
  id                text primary key,            -- <run_id>-<platform>-<n>
  run_id            text not null,
  topic             text,
  platform          text not null check (platform in ('substack', 'linkedin', 'instagram')),
  n                 int  not null,
  title             text,
  subtitle          text,
  body              text,
  hashtags          text[] not null default '{}',
  image_text        text,
  image_prompt      text,
  alt_text          text,
  image_url         text,
  sources           jsonb not null default '[]',
  revision          int  not null default 0,
  status            text not null default 'draft' check (status in ('draft', 'approved', 'rejected')),
  feedback_history  jsonb not null default '[]',  -- what you asked in the chat review, and what the editor did
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  approved_at       timestamptz
);
create index if not exists content_items_run_id on public.content_items (run_id);

-- 3. Security: n8n writes with the secret key (it bypasses RLS).
--    The public (anon key) can only READ approved content. Drafts and runs stay private.
alter table public.content_runs  enable row level security;
alter table public.content_items enable row level security;
drop policy if exists "Approved content is public" on public.content_items;
create policy "Approved content is public" on public.content_items
  for select to anon using (status = 'approved');

-- 4. Public bucket for the assets (images + approved content packs).
--    Anyone with the link can read a file; only n8n can write.
insert into storage.buckets (id, name, public)
values ('content', 'content', true)
on conflict (id) do update set public = true;
