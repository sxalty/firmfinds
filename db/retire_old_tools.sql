-- Run once in Supabase's SQL Editor, after the prep-only site is live (2026-11-17), to
-- delete what the old site's tools kept: saved jobs and companies, past searches of Find
-- companies and Find jobs, readers' problem reports on briefs, and who was given the
-- sample brief. The code that used these tables is on the archive/old-tools branch, with
-- their definitions in that branch's db/schema.sql if they're ever needed again.
-- This deletes the rows for good; nothing else reads them.
drop table if exists saved_jobs;
drop table if exists saved_companies;
drop table if exists past_searches;
drop table if exists brief_reports;
drop table if exists sample_brief_given;
