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
  -- Search credits the use cost, saved when it finishes.
  tavily_credits numeric,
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
-- counted too; 2026-10-25: job searches). Dropping and re-adding the rule makes this file safe to run again.
alter table usage_events drop constraint if exists usage_events_kind_check;
alter table usage_events add constraint usage_events_kind_check
  check (kind in ('research', 'discover', 'lookup', 'lookup_search', 'jobs'));
