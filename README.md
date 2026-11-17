# FirmFinds

A prep tool for job seekers: paste a job you've picked and get a cited prep sheet in about two minutes (since 2026-11-16; see `PLAN.md`). It grew from, and still includes, an agentic research tool that turns a company name into a short cited brief before a sales call or internship conversation, and helps find companies and jobs. Live at **https://firmfinds.com**. Built with LangGraph, Tavily, and UIUC Lumen's open models, on free tiers. See `docs/DESIGN.md` for how the workflow works.

New to the code? Start with [`docs/OVERVIEW.md`](docs/OVERVIEW.md): a map of the folders, how one brief flows through them, and where to change what.

## Setup

1. Install [uv](https://docs.astral.sh/uv/).
2. Install dependencies: `uv sync`
3. Copy `.env.example` to `.env` and add your free API keys:
   - `TAVILY_API_KEY` from https://app.tavily.com (1,000 free credits/month)
   - `LUMEN_API_KEY` from https://lumen.ncsa.illinois.edu (Profile → API keys; University
     of Illinois accounts). Acknowledge the models listed in `firmfinds/ai/lumen.py`
     in your Lumen profile. Use one key per place the app runs.
4. The app uses UIUC Lumen's models. Fast steps (analysts, discovery, website lookup) and
   careful steps (writer, reviewer) and the fact-checker each try an ordered list of models;
   change them with `LUMEN_FAST_MODELS` / `LUMEN_CAREFUL_MODELS` / `LUMEN_CHECK_MODELS`. To compare Lumen's
   models: `uv run python -m evals.models`.
5. Optional, for accounts and uses that survive restarts: create a free Supabase project,
   run `db/schema.sql` and then `db/known_websites.sql` in its SQL Editor, and set `SUPABASE_URL`,
   `SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL` (the session pooler address) and
   `GUEST_SALT` (see `.env.example`). Without them everyone is a guest and uses are
   counted in memory.

## Use it in a browser

```
uv run python -m firmfinds serve
```

To test on a laptop whose `.env` has the live `DATABASE_URL`, use `uv run python -m evals.local_server` instead: the same app and data, but uses are counted in memory, so testing can't use up the live site's limits.

Then open http://127.0.0.1:8000. Four tabs: **Research a company** (a name, and optionally the website, which it can find for you → a cited brief, with live progress), **Find companies** (industry, location, size → up to 12 companies to sort, each with a "Research" button), and **Find jobs** (a field or job title, a country, salary range and level → remote jobs from Himalayas; or a company → the jobs on its own Greenhouse, Lever, Ashby, SmartRecruiters or Workday careers page, also from "Jobs at …" on each company card. Each job has Apply, LinkedIn and "Research" buttons. No keys needed, and a job search doesn't use an hourly use), and **Ask your briefs** (signed in: questions answered only from your saved briefs). **Prep for a job** (described below) is on the new home page on trial, http://127.0.0.1:8000/new; it left the tabs on 2026-11-17. If a name looks misspelled ("Datadg"), the page asks "Did you mean Datadog?" and lets you keep the name as typed. Before any credits are spent, the website is opened to check it mentions the company. In a brief, click an email or phone number to copy it. Each person runs one search at a time, so the free credits can't be spent twice by accident. With Supabase set up, **Sign in** (top right) offers email and password, and password reset; the line under the title shows the uses left this hour and when the next one comes back. Use `--port` to pick another port.

### Prep for a job

On the new home page (`/new`), paste a job link or the whole posting into the one big bar and press **Build prep sheet** (typing just a company and role was dropped on 2026-11-17: the result had no job in it). The bar has its button inside and grows into a large text area when a whole posting is pasted; Enter builds from a link. The sheet appears right below the bar, and saved sheets are listed beside the page. What people see is called a **prep sheet**; the code and the database still call it a pack (`prep/pack.py`, the `prep_packs` table). Three things happen, each only when still needed:

1. **The posting is read** into fixed fields: company, role, team, skills, pay with its period, location, deadline, link (`firmfinds/prep/posting.py`). A Greenhouse, Lever, Ashby, SmartRecruiters or Workday link is read from that board's own public JSON. Any other link is read as FirmFinds, only where the site's robots.txt allows, using the page's schema.org JobPosting block when it has one. One AI call then points at what code couldn't read (always the skills), and code keeps a value only if the posting's words contain it, works out pay and its period from the quoted words itself, and takes a deadline only from words that say deadline. Only the fields the posting states are shown; one line names the rest ("The posting doesn't say: pay, deadline."). LinkedIn, Handshake and Indeed links can't be read (sign-in walls, robots.txt): copy the whole posting into the box instead. Pasted text under 200 characters is refused as too short to be a posting. This step counts as a website lookup, not a use.
2. **The company's website is found** as on Research a company, asking which company when the name is shared; a website box appears only when none is found.
3. **The pack is built** (one use, like a brief): the company is researched exactly as a brief is, with the same caches, update mode and fact-checker, and the pack is cut from that brief by code (`firmfinds/prep/pack.py`): what they do, how they make money, growing or shrinking, 3–5 dated news items, and the leaders, those matching the role's team first. One AI call writes "why this company" talking points and questions for a recruiter and for a hiring manager from the pack's numbered facts and the posting's own lines (its duties, team and requirements), at the level the title names (intern, early career, experienced). Code drops any that names a fact the pack doesn't have, or a number, date or name neither its facts nor the posting state, and any talking point resting on no company fact; an AI check of what remains against its own facts drops unsupported claims with nothing to match on ("revenue fell"), when a second look agrees. Code also leaves out questions about money or the company's finances, and keeps at most one question of each kind that draws on company news, so the rest are about the job. The company's other open roles come from Find jobs' careers-page reader (`firmfinds/prep/roles.py`); when none can be read, the section is left out.

A new company costs what a brief does (about 11 Tavily credits) plus 2–4 small AI calls; the first real pack (Discord, 2026-11-16) took 47 seconds. A signed-in account's second job at a company researched in the last day costs no credits: the pack is cut from that brief. Prep sheets are saved like briefs (the `prep_packs` table for accounts, the browser for guests), one per job, newest first, and reopen free (the star that pinned one was removed on 2026-11-17). The company's brief is saved too.

## Run from the terminal

```
uv run python -m firmfinds research "Datadog" datadoghq.com
```

A brief costs up to 15 Tavily credits (about 9 for the planned searches, 8 when the company has a Wikipedia article, which then replaces the overview search, plus up to 4 the ReAct agents may spend on their own) and about 10–18 AI calls (at most 25), so the free tier covers roughly 65 briefs a month. Tavily responses are cached for 24 hours in Supabase's `search_cache` table (`db/schema.sql`), and only there, so repeating a run mostly reuses them even after the server sleeps. Runs without a database (terminal runs and evals on a laptop) cache nothing and pay for every search. Each run writes a log (every step, including each agent's reasoning, tool calls, and stop reason, plus the internal expert review), the brief, its sources, and a readable `_review.md` of the internal expert review to `runs/`. The review is for the developer only and never appears in the brief.

### Find companies to research

```
uv run python -m firmfinds discover --industry "B2B SaaS" --location "Minnesota Twin Cities" --size 100-200
```

Returns up to 12 companies named in web sources: those in your area first, then elsewhere, then those whose website couldn't be confirmed. Each has its website check, location, distance, and size (from a source, or marked ≈ as an AI estimate), and the command to research it. Size is optional and only ranks results; it can be a range (`100-200`) or open-ended (`500+`, `under 50`). A search costs about 3 Tavily credits (its one page read is free) and 4 AI calls.

## Settings

Menu → Settings: theme, text size, font (Atkinson Hyperlegible Next, Noto Sans, Lato; files and licences in `firmfinds/web/static/fonts/`), and spacing. Signed in, they're kept in the `user_settings` table (`db/schema.sql`) so every device matches; guests' stay in the browser. Signed in, Settings can also delete all briefs or the whole account, each after a confirm screen.

Menu → Saved opens `/saved`: Saved jobs and Saved companies, each drawn as the exact card it was saved from (Save job on Find jobs, Save on Find companies), with Download as CSV for companies. Signed in, they're kept in the `saved_jobs` and `saved_companies` tables; guests' stay in the browser.

## Site pages

Each tool has its own address (`/`, `/companies`, `/jobs`, `/ask`, `/saved`), and `/about`, `/legal` and the new home page `/new` are pages shown inside the same page (`/prep`, Prep for a job's old address, opens `/new`); `TOOL_PAGES` in `firmfinds/web/app.py` lists their titles and descriptions and feeds `/sitemap.xml`. The sample brief, `firmfinds/web/sample_brief.md` (AMD), has no page: each guest's browser and each account gets it once as an ordinary past brief.

`/legal` is one Privacy and Terms page (`firmfinds/web/static/legal.html`); every screen's footer links to it and gives the contact address. An address that doesn't exist gets `not-found.html`, while `/api/` calls and missing files under `/static/` still get a plain JSON error. If the page changes, update its effective date and, before an important change, show a notice on the home page, as it promises. `/.well-known/security.txt` says where to report a security problem; it expires the day the domain's registration ends (`SECURITY_TXT` in `firmfinds/web/app.py`), so renew both together.

## Quality dashboard

Admins open it from a **Dashboard** button next to Log out (there is no `/dashboard` address). It shows what recent research runs cost (Tavily credits, tokens, time, pages read free) and how good they were (claims removed by the fact check, bullets, backup models, the hidden reviewer's scores), with Tavily credits and about how many new-company briefs are left this month, briefs with a step error, and each job's AI models on that server. **Limits right now** at its top lists each limit with a green ✓ when it's fine or a red ✗ when it's stopping people, with its numbers: Tavily's credit counter, research for everyone (the credit reserve), guests' share of credits, and everyone's and guests' uses for the day (`Usage.limits` in `firmfinds/accounts/usage.py`); hourly limits aren't listed, since they clear within the hour. A model counts as a backup only when it isn't first for its job. Only accounts listed in `ADMIN_USER_IDS` (Supabase user ids, comma-separated, in `.env` and on Render) see the button and its data. Each run saves a one-line summary to the `run_stats` table (`db/schema.sql`), without who ran it.

## Put it online (Render)

Live at **https://firmfinds.com** (also at https://firmfinds.onrender.com). The app runs on Render's free plan as one web service that serves both the page and the API (`render.yaml`).

Render deploys `main` from GitHub on every push.

1. Sign in at https://render.com with GitHub and install Render on your own account, for the copy only.
2. New → Blueprint → choose the copy. Render reads `render.yaml`, which pins Python and uv with `PYTHON_VERSION` and `UV_VERSION`.
3. When asked, paste `TAVILY_API_KEY`, a Lumen key made just for the server (`LUMEN_API_KEY`), and the Supabase settings (`SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL`). They're stored in Render, never in git; `GUEST_SALT` is generated by Render. In Supabase, set the Site URL and a Redirect URL to the Render link.
4. Wait for the first deploy (a few minutes), then open the `onrender.com` link.
5. Custom domain (optional): in the service's **Settings → Custom Domains**, add the domain and `www.` version; at the DNS provider, add a CNAME for each pointing to the `onrender.com` name, set to **DNS only** on Cloudflare (proxying it a second time can block Render's certificate and changes the visitor address the app reads from `CF-Connecting-IP`). Then add the domain to Supabase's Site URL and Redirect URLs.

The free service sleeps after 15 minutes without visitors, so the first visit afterwards waits about a minute. Its disk is wiped on restart, so run logs start over; uses and the 24-hour search cache are kept in Supabase. Sign-up and password-reset emails are sent through Brevo from `noreply@firmfinds.com` (set in Supabase's SMTP settings, not in code); the domain is authenticated in Brevo (DKIM) and has a DMARC record set to quarantine. Mail to `hello@`, `reports@` and `noreply@firmfinds.com` is forwarded to the project's Gmail by Cloudflare Email Routing.

**Uses left** protect the free Tavily credits and Lumen coins (a brief costs up to 15 credits and about 0.05 coins; Lumen refills 0.1 coins an hour). A brief, a prep sheet or a company search is one use, and each comes back 60 minutes after it started. Defaults, changeable as environment settings without code (see `pools_from_env` in `firmfinds/accounts/usage.py` for all of them): `USES_PER_HOUR_SIGNED_IN=6`, `USES_PER_HOUR_GUEST=3`, `USES_PER_HOUR_ALL_GUESTS=6` (all guests together), `USES_PER_HOUR_ALL=20` and `USES_PER_DAY_ALL=40` (everyone together), `USES_PER_DAY_ALL_GUESTS=20` (all guests together, so accounts keep half of each day), `CREDIT_RESERVE=100` (nothing that searches starts when Tavily has fewer free credits left this month), and `CREDITS_KEPT_PER_DAY=10` (guests stop sooner: 10 credits for each day left in the month, plus one brief's worth, are kept for accounts, so a guest script can't use up the month; each midnight UTC releases a day's credits to guests). Website lookups and their paid fallback search have their own, smaller pools. Questions to Ask your briefs (signed in only) have their own pool: `QUESTIONS_PER_HOUR_SIGNED_IN=20`; they use no search credits. Problem reports have a limit for everyone together (30 an hour, 100 a day; `firmfinds/research/reports.py`). Links every brief cites are shared in the `shared_links` table for a month (see `firmfinds/research/shared_links.py`), so a repeat company costs about half the Tavily credits; `uv run python -m evals.shared_links "Company" website` measures it. At most 5 runs go at once (`MAX_RUNS_AT_ONCE`), one per person: an account across all its devices and tabs, a guest by network. `uv run python -m evals.parallel [accounts] [--real]` runs briefs for several pseudo accounts at once and prints their times and the server's peak memory (free with offline fakes; `--real` uses Lumen and today's cached searches). They also apply on your laptop; raise them in `.env` if they get in the way.

## Test

```
uv run pytest
uv run ruff check . && uv run ruff format --check .
npx prettier@3.3.3 --check "firmfinds/web/static/*.{js,css,html}"
```

Python follows ruff; the page's JavaScript, CSS and HTML follow Prettier (`.prettierrc.json`). Replace `--check` with `--write` to format them.

`uv run pytest` includes `tests/e2e/`, which uses the site as a person does: a real hidden Firefox (downloaded the first time) on the real page and server, covering research, past briefs, Find companies, Find jobs, accounts, Ask your briefs, settings, phones, the dashboard, limits and failures. Only outside services are faked (AI, search, job boards, Supabase's sign-in servers), and a test fails on any script error or any attempt to reach the internet. A failed test leaves a screenshot and a replayable trace in `runs/e2e-failures/`; open one with `uv run playwright show-trace <trace.zip>`. For only the fast tests, `uv run pytest -m "not e2e"`; to watch the browser, `uv run pytest tests/e2e --headed`; to try Chromium, `uv run pytest tests/e2e -o addopts="" --browser chromium`.

Tests use fake Tavily and AI services, so they need no API keys. `tests/security/` holds the abuse tests: attempts to get around the limits, overload the server, or run up the Tavily and Lumen bills, built from 2020–2026 security research (see "Abuse and limits" in `docs/DESIGN.md`). `docs/SECURITY_ROUTINE.md` is the repeating security check that goes with them. They mirror the code's folders (`tests/research/` tests `firmfinds/research/`, and so on) and include four kinds beyond ordinary examples (see "Testing" in `docs/DESIGN.md`): property-based tests (`test_properties.py`, with Hypothesis), metamorphic tests (`tests/research/test_metamorphic.py`), fault injection (`tests/web/test_faults.py`), and a real-database test that runs only when `TEST_DATABASE_URL` is set:

```
TEST_DATABASE_URL="<a throwaway database, never the live one>" uv run pytest tests/accounts/test_usage_postgres.py
```

Quality checks (each should report no problems):

```
uv run pytest --cov=firmfinds --cov-branch      # line and branch coverage (97% with branches)
uv run --with pyright pyright                    # type checker
uv run --with bandit bandit -q -r firmfinds      # security check
uv run --with vulture vulture firmfinds --min-confidence 80   # unused code
```

To check the page in a real browser at phone, tablet, and desktop sizes (and dark mode): sideways scrolling, tap targets under 44 px, and accessibility problems found by axe. It uses the offline fakes, so it costs nothing; screenshots go to `runs/page_check/`:

```
uv run --with playwright python -m playwright install firefox     # once
uv run --with playwright --with axe-playwright-python python -m evals.page_check
```

To see how many people the site can hold at once, on this computer and for free: the real app and SQL on a temporary database, kept to Render's free CPU and memory (Linux with systemd), with simulated people using every feature at random. About 2.5 minutes or more per step, longer with big crowds. `--pages` is a small check of only the page, its files and `/health`, and takes an address:

```
uv run --no-project --python 3.12 --with pgserver --with httpx python evals/load_test.py 10,25,50,100 150
uv run --no-project --python 3.12 --with pgserver --with httpx python evals/load_test.py --pages https://firmfinds.com
```

To measure the fact-checker on real sources with 22 planted hallucinations and 11 true claims (uses about one AI call per round, no Tavily credits):

```
uv run python -m evals.fact_check 3
```

To measure Ask your briefs on a frozen copy of 12 saved briefs and 31 questions (`evals/ask_cases.json`): whether the right brief lines reach the answer, whether the answer cites them, and whether questions the briefs can't answer stay "Not found" (3 or 4 AI calls a question, no Tavily credits). `--refresh-searches` saves the search plans that `tests/ask/test_ask_cases.py` checks without AI:

```
uv run python -m evals.ask_briefs
uv run python -m evals.ask_briefs --refresh-searches
```

To check contact details (emails and phone numbers) on real websites, using the app's own cleaning and checking code (about 10–17 Tavily credits per set, every run; no AI calls). `main` covers 27 countries; `emerging` covers 20 fast-growing tech countries from StartupBlink's 2026 index plus Latin America, Eastern Europe, and Africa:

```
uv run python -m evals.contacts main
uv run python -m evals.contacts emerging
```

To plant 136 realistic fake bugs one at a time and check the tests catch each one (no API calls; about an hour and a half):

```
uv run python -m evals.mutants
```

To measure what a prep pack lets through: 72 talking points and questions for three real briefs, 43 of them planted (an invented figure, date, name or event, a contradiction, an exaggeration). The first command is the code rule alone and free; `check` adds the AI check on Lumen (no Tavily credits). On 2026-11-16: 34 of 43 dropped by code alone, 43 of 43 with the check, and 29 of 29 true ones kept, four rounds running:

```
uv run python -m evals.prep_talk
uv run python -m evals.prep_talk check
```

To re-run the last steps (writer, checks, fact-checker) of the latest saved brief of each company with today's rules, and flag anything a reader would find wrong (2 AI calls per company, no Tavily credits):

```
uv run python -m evals.replay 15
```

Before merging a change to the code checks, see what it does to every saved brief (free, no AI or Tavily); read each line it lists:

```
uv run python -m evals.replay_checks
```

To see what everyone's shared links save, one company researched twice (one full brief, about 13 credits, plus the second run):

```
uv run python -m evals.shared_links "Notion" notion.so
```

To pressure test Lumen's models, under load and on 30 cases built to trick the fact-checker, such as prompt injections and claims the model remembers but the source doesn't state (Lumen coins only):

```
uv run python -m evals.lumen_pressure load
uv run python -m evals.lumen_pressure hard 3
```

To check every company in the list of well-known websites: typed four ways, visited, judged by the AI, and searched when doubtful (Lumen coins, and 1 Tavily credit per doubtful row):

```
uv run python -m evals.known_websites
```
