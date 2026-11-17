-- FirmFinds's database (Supabase Postgres).
-- Run once in Supabase: SQL Editor → New query → paste this file → Run.
-- Safe to run again: it only creates what doesn't exist yet.

-- One row for each brief or company search someone starts. The server counts a person's
-- rows from the last hour to know how many uses they have left (see firmfinds/usage.py).
create table if not exists usage_events (
  id bigint generated always as identity primary key,
  -- A signed-in account (deleting the account deletes its rows) ...
  user_id uuid references auth.users (id) on delete cascade,
  -- ... or a guest, known only by a salted hash of their network address.
  guest_hash text,
  kind text not null,
  started_at timestamptz not null default now(),
  -- Every row belongs to exactly one of the two.
  check ((user_id is null) <> (guest_hash is null))
);

-- Indexes make "this person's uses in the last hour" fast without reading every row.
create index if not exists usage_events_user_recent on usage_events (user_id, started_at);
create index if not exists usage_events_guest_recent on usage_events (guest_hash, started_at);
create index if not exists usage_events_recent on usage_events (started_at);

-- Row-level security on, with no rules: the public key the page uses can't read or change
-- this table. Only the server, connected as the database owner, can.
alter table usage_events enable row level security;

-- The kinds of use (2026-10-23: website lookups and their paid fallback search are
-- counted too; 2026-10-25: job searches; 2026-10-29: questions to Ask your briefs).
-- Dropping and re-adding the rule makes this file safe to run again.
alter table usage_events drop constraint if exists usage_events_kind_check;
alter table usage_events add constraint usage_events_kind_check
  check (kind in ('research', 'discover', 'lookup', 'lookup_search', 'jobs', 'ask'));

-- Briefs saved to an account (2026-10-28: signed-in briefs are saved automatically, the owner:
-- "it is a SaaS not a top secret build"; anyone can delete one or all of theirs). One row
-- per company per account, the latest; the server keeps at most 50 per account.
create table if not exists saved_briefs (
  id bigint generated always as identity primary key,
  -- Deleting the account deletes its briefs.
  user_id uuid not null references auth.users (id) on delete cascade,
  company text not null,
  -- What the page shows: the brief's HTML, its Markdown, and its numbered sources.
  brief jsonb not null,
  saved_at timestamptz not null default now()
);

create unique index if not exists saved_briefs_one_per_company
  on saved_briefs (user_id, lower(company));
create index if not exists saved_briefs_recent on saved_briefs (user_id, saved_at desc);

-- Like usage_events: the page's public key can't read or change this table; only the
-- server, connected as the database owner, can.
alter table saved_briefs enable row level security;

-- Jobs saved from Find jobs (2026-10-31): one row per job page per account, for the
-- Menu's Saved jobs. Deleting the account deletes them.
create table if not exists saved_jobs (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users (id) on delete cascade,
  title text not null,
  company text not null default '',
  location text not null default '',
  url text not null,
  saved_at timestamptz not null default now(),
  unique (user_id, url)
);
create index if not exists saved_jobs_recent on saved_jobs (user_id, saved_at desc);
alter table saved_jobs enable row level security;

-- Companies saved from Find companies (2026-10-31): one row per company name and website
-- per account, for the Menu's Saved companies (research later, or download as CSV).
-- website is '' when Find companies couldn't confirm one. Deleting the account deletes them.
create table if not exists saved_companies (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users (id) on delete cascade,
  name text not null,
  website text not null default '',
  research_website text not null default '',
  does text not null default '',
  location text not null default '',
  employees text not null default '',
  search text not null default '',
  saved_at timestamptz not null default now(),
  unique (user_id, name, website)
);
create index if not exists saved_companies_recent on saved_companies (user_id, saved_at desc);
alter table saved_companies enable row level security;

-- The exact card each item was saved from, so the Saved page draws it again
-- (2026-10-31, "Only save the exact card").
alter table saved_jobs add column if not exists card jsonb not null default '{}';
alter table saved_companies add column if not exists card jsonb not null default '{}';

-- Useful links shared by everyone's briefs (2026-10-29, "Reuse everyone's useful
-- links and update it everytime someone run the same company and it is more than a month
-- apart"). One row per company and website: the links its latest brief cited, by search
-- group. Only public web links; never who researched the company.
create table if not exists shared_links (
  company_key text not null,
  domain text not null,
  links jsonb not null,
  saved_at timestamptz not null default now(),
  primary key (company_key, domain)
);

-- Like the tables above: only the server, connected as the database owner, can use it.
alter table shared_links enable row level security;

-- One summary per research run, for the quality dashboard (2026-10-30): cost (Tavily
-- credits, tokens, time) and quality (claims removed, bullets, backup models, errors,
-- the hidden reviewer's scores). The company, never who ran it. Shown only to the
-- accounts in ADMIN_USER_IDS.
create table if not exists run_stats (
  id bigint generated always as identity primary key,
  started_at timestamptz not null,
  company text not null,
  summary jsonb not null,
  unique (started_at, company)
);
create index if not exists run_stats_recent on run_stats (started_at desc);

-- Like the tables above: only the server, connected as the database owner, can use it.
alter table run_stats enable row level security;

-- Readers' problem reports on a line of a brief (2026-10-30): the company, the line, a
-- reason, an optional note. Never who sent it. Shown on the quality dashboard.
create table if not exists brief_reports (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  company text not null,
  line text not null,
  reason text not null,
  note text not null default ''
);
create index if not exists brief_reports_recent on brief_reports (created_at desc);
alter table brief_reports enable row level security;

-- A reader's settings (2026-10-30): theme, text size, font, and spacing, so every device
-- looks the same. Deleting the account deletes them.
create table if not exists user_settings (
  user_id uuid primary key references auth.users (id) on delete cascade,
  settings jsonb not null,
  updated_at timestamptz not null default now()
);
alter table user_settings enable row level security;

-- Accounts already given the sample brief as a saved brief (2026-11-14), so one deleted
-- stays gone after signing in again. Deleting the account deletes its row.
create table if not exists sample_brief_given (
  user_id uuid primary key references auth.users (id) on delete cascade,
  given_at timestamptz not null default now()
);
alter table sample_brief_given enable row level security;

-- The page's public key (Postgres's anon and authenticated roles) gets no rights on any of
-- these tables (pentest, 2026-10-31). Supabase grants both roles everything on new tables,
-- and row-level security doesn't cover TRUNCATE, so those roles could still empty a table.
-- The server connects as the owner and needs none of these grants.
revoke all on table usage_events, saved_briefs, saved_jobs, saved_companies, shared_links,
  run_stats, brief_reports, user_settings, sample_brief_given from anon, authenticated;

-- Tavily search results for 24 hours, shared by everyone's runs (2026-11-03): the cache
-- was a folder on the server's disk, which Render wipes when the free server sleeps, so a
-- company researched twice in a day paid for every search twice. One row per search (a
-- hash of the query and its settings) holding Tavily's answer: public web results only,
-- never who searched. Rows older than a day are deleted when a new one is saved.
create table if not exists search_cache (
  key text primary key,
  response jsonb not null,
  saved_at timestamptz not null default now()
);
create index if not exists search_cache_age on search_cache (saved_at);
alter table search_cache enable row level security;
-- Like the tables above: the page's public roles get no rights (pentest, 2026-10-31).
revoke all on table search_cache from anon, authenticated;

-- Websites of well-known companies, so they give the right site every time with no AI
-- call (firmfinds/discovery/known_websites.py). Public facts, never who looked them up.
-- Filled by db/known_websites.sql.
create table if not exists known_websites (
  name_key text primary key,
  company text not null,
  website text not null
);
alter table known_websites enable row level security;
revoke all on table known_websites from anon, authenticated;

-- The app stopped using this column on 2026-11-08. Run only after that code is live.
alter table usage_events drop column if exists tavily_credits;

-- Past runs of Find companies and Find jobs (2026-11-09), reopened free from the tool's side
-- panel: each account's newest 10 of each, one row per search. Deleting the account deletes them.
create table if not exists past_searches (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users (id) on delete cascade,
  tool text not null check (tool in ('companies', 'jobs')),
  search_key text not null,
  label text not null,
  form jsonb not null,
  results jsonb not null,
  saved_at timestamptz not null default now(),
  unique (user_id, tool, search_key)
);
create index if not exists past_searches_recent on past_searches (user_id, tool, saved_at desc);
alter table past_searches enable row level security;
revoke all on table past_searches from anon, authenticated;

-- Prep sheets ("prep packs" in the code) from "Prep for a job" (2026-11-16), saved like
-- briefs and reopened free: one row per job per account (job_key: the job's link without
-- tracking parts, or "company|role" for a pasted posting). The newest 50 are kept.
-- Deleting the account deletes them.
create table if not exists prep_packs (
  id bigint generated always as identity primary key,
  user_id uuid not null references auth.users (id) on delete cascade,
  job_key text not null,
  company text not null,
  role text not null,
  -- What the page shows: the posting's fields, the pack's HTML and text, its sources.
  pack jsonb not null,
  saved_at timestamptz not null default now(),
  unique (user_id, job_key)
);
-- The star that pinned a sheet was removed on 2026-11-17; dropping its column also
-- drops the index that sorted by it.
alter table prep_packs drop column if exists starred;
create index if not exists prep_packs_recent on prep_packs (user_id, saved_at desc);
alter table prep_packs enable row level security;
revoke all on table prep_packs from anon, authenticated;
