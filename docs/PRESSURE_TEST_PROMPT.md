# Pressure-test prompt for FirmFinds

Paste everything below the line into a new Claude Code session started in this folder.
It is written to go all out: no saving Tavily credits, Lumen coins or Claude tokens.

---

You are pressure-testing **FirmFinds**, a FastAPI + LangGraph app in this repository, live at
https://firmfinds.com (also https://firmfinds.onrender.com, Render free plan: 512 MB, one
instance, sleeps after 15 idle minutes, disk wiped on restart). Budget is not a concern:
spend Tavily credits, Lumen coins and your own tokens freely. Go wide and deep, and keep
going until every area below has evidence. Use subagents in parallel for independent
areas, each in its own git worktree.

## Read first (do not skip)

`CLAUDE.md`, `PLAN.md`, `docs/OVERVIEW.md`, `docs/DESIGN.md` (especially "Abuse and
limits"), `README.md`, `firmfinds/web/app.py` (every route, `RunSlots`, `RequestRate`,
`BodyLimit`, `stream_run`, `visitor_address`), `firmfinds/accounts/usage.py` (`pools_from_env`,
`try_start`, the Postgres store and its 4-connection pool), `firmfinds/core/budget.py`,
`firmfinds/research/graph.py`, `tests/security/` (what is already covered, and
`harness.py`, which you should reuse), `evals/parallel.py`.

## What exists to attack

| Route | Cost | Guard today |
|---|---|---|
| `GET /api/research?company&website&full` | up to 15 Tavily credits, 10–25 Lumen calls, 30–150 s streamed | uses pool (6/h account, 3/h guest, 6/h all guests, 15/h everyone, 40/day), one run per person, 5 runs at once, credit reserve 100 |
| `GET /api/discover?industry&location&size` | ~3 credits, 4 AI calls, streamed | same uses pool and run slots |
| `GET /api/website?company` | 1 AI call, maybe 1 paid search | lookups and lookup-search pools, no run slot |
| `GET /api/jobs?field&company&website&country&salary_min&salary_max&level` | Himalayas + careers pages + site visits, maybe 1 AI call | jobs pool, no run slot |
| `GET /api/ask?question` | 3 AI calls, signed in only | questions pool, 10 asks at once, one per account |
| `GET /api/limits` | database read | 30/min per visitor, 5,000 visitors remembered |
| `POST /api/report` | database write, guests too | 10/min per visitor |
| `/api/briefs`, `/api/briefs/{id}`, `/api/saved-jobs`, `/api/saved-companies`, `/api/account/settings`, `/api/account/delete` | database | signed in, 30/min |
| `GET /api/dashboard` | database | admins only (`ADMIN_USER_IDS`), 404 for everyone else |
| `/`, `/saved`, `/static/*`, `/health` | static | none |

Identity: guests are a salted hash of `CF-Connecting-IP` (live) or the rightmost
`X-Forwarded-For` / connection (local). Accounts are Supabase JWTs.

## Two arenas

**Arena A: local, real services, limits raised.** Run the app locally with the real `.env`
(real Lumen, real Tavily, real Supabase or the in-memory store) exactly as Render starts
it (`render.yaml`: uvicorn with `--proxy-headers --forwarded-allow-ips "*"`). Raise the
hourly and daily pools and `MAX_RUNS_AT_ONCE` through environment settings, so you measure
what the code, Lumen, Tavily, memory and the database can take, not where the limits sit.
Cap the process at 512 MB (`systemd-run --user --scope -p MemoryMax=512M` or
`prlimit --as`) to match Render. Also run once with the real defaults, to prove the limits
themselves hold under load.

**Arena B: the live site, black box.** Hit https://firmfinds.com from outside, the way a
stranger would. Measure cold start after 15+ idle minutes, then concurrency, limits, and
behaviour under abuse. Use guest requests and the test accounts the owner creates for you
(ask the owner for as many confirmed accounts as the tests need; never create them by
bypassing email confirmation). Watch the admin Dashboard and Render's logs and metrics
while it runs.

## Areas to cover, each with numbers

1. **Capacity and latency.** Ramp concurrent briefs 1 → 5 → 10 → 25 → 50 (Arena A with raised
   limits; Arena B up to whatever the limits allow, then past them). For each step: p50 / p95
   / max time to first streamed byte and to finished brief, error rate by status code,
   peak RSS, CPU, open file descriptors, threads, database connections in use. Find the
   knee where it degrades and the point where it fails, and say which resource ran out.
   Same for `/api/discover`, `/api/jobs`, `/api/website`, `/api/ask`. Use `locust`, `k6` or
   an `httpx`/`asyncio` script (`uv run --with locust ...`); streamed routes need a client
   that reads the stream to the end.
2. **Mixed realistic traffic.** A soak of 30–60 minutes with a realistic mix (page loads,
   `/api/limits` polling, lookups, briefs, discovers, jobs, saved briefs, asks, reports)
   from many guests and accounts. Look for memory growth (the `RequestRate` visitor map,
   run logs in `runs/`, caches), slowdowns, leaked run slots, and stuck streams.
3. **Cheap-route floods.** Flood `/`, `/static/*`, `/health`, `/api/limits`, `/api/settings`
   and `/api/report` at hundreds to thousands of requests per second. Does a flood of cheap
   requests starve running briefs (one uvicorn worker, a thread pool for sync routes, 4
   database connections)? Does `/health` keep answering so Render doesn't restart it?
4. **Slow and held-open clients.** Slowloris-style partial requests, clients that open a
   brief stream and never read it, read one byte a minute, or disconnect mid-run. Does the
   run slot come back? Does the use still count? Does the server's memory or thread count
   grow?
5. **Limit and slot races.** Fire many identical requests at the same instant (one account,
   many tabs; one guest, many connections; many accounts at once) at `research`,
   `discover`, `website` (and its paid fallback search), `jobs`, `ask`. Count how many
   started versus what the pools allow, both with the in-memory store and with Postgres.
   Any overrun is a bug.
6. **Identity games.** Live and local: forged `CF-Connecting-IP`, `X-Forwarded-For`
   chains, `Forwarded`, `X-Real-IP`, IPv6 forms of one address, many IPv6 /64s, the
   `onrender.com` address (which skips Cloudflare) versus `firmfinds.com`. Expired,
   unsigned, wrong-algorithm and other-project JWTs. Can one person get more than one
   guest's share, or any share of signed-in pools?
7. **Denial of wallet.** Inputs that make one use cost as much as possible: company names
   and websites that maximise searches, page reads, agent tool calls, retries and tokens
   (huge pages, pages that redirect in loops, sites that drip bytes, pages full of hidden
   instructions telling the agents to keep searching). Check that each run stops at its
   credit pool, 25 AI calls, 8,000 output tokens per answer and 150 seconds, and record the
   worst real cost you can reach per use. Same for `ask` (long questions, many saved
   briefs) and `jobs` (companies whose careers pages are huge or slow).
8. **Upstream failure under load.** Lumen slow, rate-limited or down (does the backup model
   path hold up at 25 concurrent runs?), Tavily out of credits or returning 429/5xx, Himalayas
   down, Supabase slow or at its connection limit, Wikipedia slow. Use fault injection
   locally (a proxy such as `toxiproxy`, or wrappers on the services bundle) as well as
   whatever happens for real. Every failure must reach the reader as a plain message,
   free the run slot, and never crash the server.
9. **Inputs at the edges, at volume.** Property-based fuzzing (Hypothesis, already a dev
   dependency) of every query parameter and JSON body: empty, 10 KB and 64 KB+ strings,
   Unicode (RTL, zero-width, emoji, combining marks, NUL), numbers out of range, wrong
   types, duplicated parameters, bodies just under and over 64 KB, chunked bodies with no
   length. Nothing may return 500 or hang.
10. **Database under pressure.** Many accounts saving, listing and deleting briefs, saved jobs
    and companies at once; one account with thousands of saved briefs (does `/api/briefs`,
    `ask`, or the brief page slow down or exceed memory?); delete account while its brief
    is running; saved-item IDs belonging to other accounts (must stay 404/0 deleted).
11. **The page itself under load.** With Playwright (`evals/page_check.py` shows the setup),
    run 10–20 real browsers at once through a full brief, Find companies, Find jobs, Saved,
    Settings, sign-in, and PDF download, at phone and desktop sizes. Record console errors,
    failed requests, layout breaks, and what the reader sees when a limit or error hits
    (every one must be a readable message with what to do next).
12. **Cold start and restart.** Measure the live wake-up after 15+ idle minutes, then
    restart mid-run (locally: kill the process; live: a redeploy if the owner agrees). What does
    a reader mid-brief see? Are uses and the shared search cache intact afterwards
    (Supabase)? Does `runs/` filling the disk matter before a restart wipes it?

## Rules

- **Do not change app code on `main`.** Work on a branch `test/pressure` (and worktrees for
  subagents). Load scripts go in `evals/pressure/`, durable regression tests in `tests/`
  (offline, with the fakes in `tests/fakes.py`, so `uv run pytest` stays free).
- **Every finding gets a failing test first**, then a fix on its own branch
  (`fix/<short-name>`), then the test passes, then `uv run pytest`, `uv run ruff check .`
  and `uv run ruff format --check .` pass. Do not merge into `main` yourself; list the
  branches for the owner, who merges with `git merge --squash` after trying the fix.
- **Do not weaken a limit to make a test pass** and do not suppress warnings.
- **Ask the owner before** anything that changes the live site's settings on Render or Supabase,
  redeploys it, deletes real data, or uses real people's accounts.
- **No secrets in output, logs, commits or the report.** Never print `.env` values or tokens.
- Stay on FirmFinds' own hosts and its own upstream accounts. Do not load-test Tavily,
  Lumen, Himalayas, Wikipedia, Supabase or Render themselves beyond what the app does
  for real; when you need an upstream to misbehave, fake it locally.

## Deliverable

`docs/PRESSURE_TEST.md`, written for the owner (a beginner; plain words, short sentences):

1. A one-paragraph verdict: how many people the live site can serve at once, and what
   breaks first.
2. A table per area: what was tried, the numbers, pass or fail.
3. Findings ranked by severity, each with: what a reader would see, how to reproduce it in
   one command, the cause, the failing test's path, and the fix branch.
4. The real cost of the test (Tavily credits, Lumen calls, time) from the Dashboard and the
   run logs.
5. What is left untested and why.

Then add one dated line to `PLAN.md` under Done for the test, the findings under Problems,
and the fixes still to merge under Next, and commit the report and scripts on
`test/pressure` and push.
