-- Lets usage_events count practice interview answers (2026-11-19). Run once in Supabase's
-- SQL Editor before deploying Practice interview; schema.sql has the same rule for a new
-- database. Safe to run again.
alter table usage_events drop constraint if exists usage_events_kind_check;
alter table usage_events add constraint usage_events_kind_check
  check (kind in ('research', 'discover', 'lookup', 'lookup_search', 'jobs', 'ask', 'practice'));
