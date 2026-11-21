# FirmFinds

A prep tool for job seekers: paste a job you've picked and get a cited prep sheet in about two minutes (see `PLAN.md`). Behind each sheet is an agentic research workflow that turns the employer's name and website into a short cited brief, which the sheet is cut from. Live at **https://firmfinds.com**. Built with LangGraph, Tavily, and UIUC Lumen's open models, on free tiers. See `docs/DESIGN.md` for how the workflow works.

The old site's four tools (Research a company, Find companies, Find jobs, Ask your briefs) were removed on 2026-11-17. The last version with them is kept on the branch `archive/old-tools` and the tag `v2-old-tools`.

New to the code? Start with [`docs/OVERVIEW.md`](docs/OVERVIEW.md): a map of the folders, how one prep sheet flows through them, and where to change what.

## Setup

1. Install [uv](https://docs.astral.sh/uv/).
2. Install dependencies: `uv sync`
3. Copy `.env.example` to `.env` and add your free API keys:
   - `TAVILY_API_KEY` from https://app.tavily.com (1,000 free credits/month)
   - `LUMEN_API_KEY` from https://lumen.ncsa.illinois.edu (Profile → API keys; University
     of Illinois accounts). Acknowledge the models listed in `firmfinds/ai/lumen.py`
     in your Lumen profile. Use one key per place the app runs.
4. The app uses UIUC Lumen's models. Fast steps (analysts, reading a posting, website lookup) and
   careful steps (writer, talking points) and the fact-checker each try an ordered list of models;
   change them with `LUMEN_FAST_MODELS` / `LUMEN_CAREFUL_MODELS` / `LUMEN_CHECK_MODELS`. To compare Lumen's
   models: `uv run python -m evals.models`.
5. Optional, for accounts and uses that survive restarts: create a free Supabase project,
   run `db/schema.sql` and then `db/known_websites.sql` in its SQL Editor, and set `SUPABASE_URL`,
   `SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL` (the session pooler address) and
   `GUEST_SALT` (see `.env.example`). Without them everyone is a guest and uses are
   counted in memory. A database made before 2026-11-17 still holds the old tools' tables;
   `db/retire_old_tools.sql` deletes them and their rows for good.

## Use it in a browser

```
uv run python -m firmfinds serve
```

To test on a laptop whose `.env` has the live `DATABASE_URL`, use `uv run python -m evals.local_server` instead: the same app and data, but uses are counted in memory, so testing can't use up the live site's limits.

Then open http://127.0.0.1:8000. The home page is the one tool, **Prep for a job** (described below), with your saved prep sheets beside it. If the employer's name looks misspelled ("Datadg"), the page asks "Did you mean Datadog?". Before a use or any credits are spent, the website is opened to check it mentions the company; a website that doesn't costs a website lookup instead, and the website box opens to correct it. Each person builds one sheet at a time, so the free credits can't be spent twice by accident. With Supabase set up, **Sign in** (top right) offers email and password, and password reset; the line under the bar shows the uses left this hour and when the next one comes back. Use `--port` to pick another port.

### Prep for a job

On the home page, paste a job link or the whole posting into the one big bar and press **Build prep sheet** (typing just a company and role was dropped on 2026-11-17: the result had no job in it). The bar has its button inside and grows into a large text area when a whole posting is pasted; Enter builds from a link. The sheet appears right below the bar, and saved sheets are listed beside the page. What people see is called a **prep sheet**; the code and the database still call it a pack (`prep/pack.py`, the `prep_packs` table). Three things happen, each only when still needed:

1. **The posting is read** into fixed fields: company, role, team, skills, pay with its period, location, deadline, link (`firmfinds/prep/posting.py`). A Greenhouse, Lever, Ashby, SmartRecruiters or Workday link is read from that board's own public JSON. Any other link is read as FirmFinds, only where the site's robots.txt allows, using the page's schema.org JobPosting block when it has one. One AI call then points at what code couldn't read (always the skills), and code keeps a value only if the posting's words contain it, works out pay and its period from the quoted words itself, and takes a deadline only from words that say deadline. Only the fields the posting states are shown; one line names the rest ("The posting doesn't say: pay, deadline."). LinkedIn, Handshake and Indeed links can't be read (sign-in walls, robots.txt): copy the whole posting into the box instead. Pasted text under 200 characters is refused as too short to be a posting. This step counts as a website lookup, not a use.
2. **The company's website is found** (`firmfinds/discovery/lookup.py`), asking which company when the name is shared; a website box appears only when none is found.
3. **The pack is built** (one use, like a brief): the company is researched exactly as a brief is, with the same caches, update mode and fact-checker, and the pack is cut from that brief by code (`firmfinds/prep/pack.py`): what they do, how they make money, growing or shrinking, 3–5 dated news items, and the leader closest to the role's team and the CEO. The company's values and interview steps come from its own website only (`firmfinds/prep/company_pages.py`: two searches limited to its domain, about 2 credits, then its pages read for free), each kept only when its quote is on the page. One AI call writes "why this company" talking points, questions they may ask you, and questions for a recruiter and for a hiring manager from the pack's numbered facts and the posting's own lines (its duties, team and requirements), at the level the title names (intern, early career, experienced). Code drops any that names a fact the pack doesn't have, or a number, date or name neither its facts nor the posting state, and any talking point resting on no company fact; an AI check of what remains against its own facts drops unsupported claims with nothing to match on ("revenue fell"), when a second look agrees. Code also leaves out questions about money or the company's finances, and keeps at most one question of each kind that draws on company news, so the rest are about the job. The sheet puts the interview parts first, then the company snapshot (2026-11-19).

A new company costs what a brief does (about 11 Tavily credits) plus 2–4 small AI calls; the first real pack (Discord, 2026-11-16) took 47 seconds. A signed-in account's second job at a company researched in the last day costs no credits: the pack is cut from that brief. Prep sheets are saved like briefs (the `prep_packs` table for accounts, the browser for guests), one per job, newest first, and reopen free (the star that pinned one was removed on 2026-11-17). The company's brief is saved too.

## Practice interview

A sheet's **Practice interview** button asks its "Questions they may ask you" one at a time (`firmfinds/web/static/practice.js`). After each answer, `POST /api/practice` makes one AI call at temperature 0 (`firmfinds/prep/practice.py`): for situation, what you did, how it turned out, and fit with the posting, it says whether the answer shows it and quotes the person's own words; code credits a part only when the quote is really in the answer, and the practice score is 1 plus the parts shown. One follow-up question per question. The first question is "Why do you want to work at <company>?", judged on something specific to the company (credited only when it shares words with one of the sheet's facts), why it matters to the person, the role, and what they'd bring; the feedback names a sheet fact to use when the answer has none. An answer can be spoken: a Speak button uses the browser's own speech-to-text where it has one (Chrome, Edge, Safari; not Firefox), so the page sets `microphone=(self)`. Under each answer box, a line shows about how long the answer takes to say (140 words a minute, or about 6 letters a word if that's more; shown to the nearest 10 seconds, since speaking pace varies too much for seconds) and whether that's short, a good length (45 s to 2 min), getting long, or too long (over 3 min), all in the browser. No search credits; answers are never stored. Its own hourly limit: `PRACTICE_PER_HOUR_SIGNED_IN=30`, `PRACTICE_PER_HOUR_GUEST=20`, `PRACTICE_PER_HOUR_ALL_GUESTS=100`, `PRACTICE_PER_HOUR_ALL=200`, `PRACTICE_PER_DAY_ALL_GUESTS=500`, `PRACTICE_PER_DAY_ALL=1000`. The live database needs `db/practice_uses.sql` run once (it lets `usage_events` count practice answers).

## What a sheet costs

The company research behind a sheet costs up to 15 Tavily credits (about 6 for the planned searches, 5 when the company has a Wikipedia article, which then replaces the overview search, plus up to 3 the ReAct agents may spend on their own), and the company's values and interview steps 2 more; a sheet makes about 10–17 AI calls (at most 25). The searches for funding, market cap and contacts, the hidden reviewer, and the brief's unused sections were removed on 2026-11-19. Tavily responses are cached for 24 hours in Supabase's `search_cache` table (`db/schema.sql`), and only there, so repeating a run mostly reuses them even after the server sleeps. Runs without a database (evals on a laptop) cache nothing and pay for every search. Each run writes a log (every step, including each agent's reasoning, tool calls, and stop reason), the brief, and its sources to `runs/`.

## Settings

Menu → Settings: theme and text size (the font is Atkinson Hyperlegible Next; files and licence in `firmfinds/web/static/fonts/`). Signed in, they're kept in the `user_settings` table (`db/schema.sql`) so every device matches; guests' stay in the browser. Settings' **Download** gives every saved prep sheet as one Markdown file (an account's come in one request, `GET /api/prep-packs/download`). Signed in, Settings can also delete all prep sheets (with the company research kept behind them) or the whole account, each after a confirm screen.

## Site pages

The home page `/`, `/about`, `/legal`, `/settings`, `/sign-in` and `/create-account` are views of the same page; `TOOL_PAGES` in `firmfinds/web/app.py` lists their titles and descriptions and feeds `/sitemap.xml`. The old site's addresses (`/new`, `/prep`, `/companies`, `/jobs`, `/ask`, `/saved`) open the home page (`MOVED_TO_HOME`, a permanent redirect).

`/legal` is one Privacy and Terms page (`firmfinds/web/static/legal.html`); every screen's footer links to it and gives the contact address. An address that doesn't exist gets `not-found.html`, while `/api/` calls and missing files under `/static/` still get a plain JSON error. If the page changes, update its effective date and, before an important change, show a notice on the home page, as it promises. `/.well-known/security.txt` says where to report a security problem; it expires the day the domain's registration ends (`SECURITY_TXT` in `firmfinds/web/app.py`), so renew both together.

## Admin dashboard

Admins open it from **Dashboard** in the Menu (there is no `/dashboard` address); it was redone for prep sheets on 2026-11-18, laid out from research on dashboards (see `firmfinds/web/static/dashboard.js`). For the last 7, 14 or 30 days, each figure beside the same figure for the period before:

- **At a glance:** prep sheets built, failures (sheets with a failed step, and links that couldn't be read), the typical time to a sheet and the time 9 in 10 beat, and Tavily credits left with about how many new sheets they hold.
- **Limits right now:** each limit with a green ✓ when it's fine or a red ✗ when it's stopping people (`Usage.limits` in `firmfinds/accounts/usage.py`); hourly limits aren't listed, since they clear within the hour.
- Prep sheets and Tavily credits per day; **where postings come from** and which sites refused; **how the company's website was found** (named in the posting, on the list of known sites, AI lookup, AI lookup with a paid search, typed in); **sheet quality** (fields stated, talking points and questions kept and left out, empty sections, values and interview steps found, backup models); **cost** by where the company facts came from; each job's AI models on that server; and the latest sheets, each with its details.
- **Copy summary** and **Download CSV** (the period's sheets).

Only accounts listed in `ADMIN_USER_IDS` (Supabase user ids, comma-separated, in `.env` and on Render) see the button and its data. Each sheet saves a one-line summary to the `run_stats` table (`db/schema.sql`, `"kind": "sheet"`), and each link that couldn't be read its site (`"kind": "refused"`), never who built it; `firmfinds/research/run_stats.py` builds the dashboard from them.

## Put it online (Render)

Live at **https://firmfinds.com** (also at https://firmfinds.onrender.com). The app runs on Render's free plan as one web service that serves both the page and the API (`render.yaml`).

Render deploys `main` from GitHub on every push.

1. Sign in at https://render.com with GitHub and install Render on your own account, for the copy only.
2. New → Blueprint → choose the copy. Render reads `render.yaml`, which pins Python and uv with `PYTHON_VERSION` and `UV_VERSION`.
3. When asked, paste `TAVILY_API_KEY`, a Lumen key made just for the server (`LUMEN_API_KEY`), and the Supabase settings (`SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL`). They're stored in Render, never in git; `GUEST_SALT` is generated by Render. In Supabase, set the Site URL and a Redirect URL to the Render link.
4. Wait for the first deploy (a few minutes), then open the `onrender.com` link.
5. Custom domain (optional): in the service's **Settings → Custom Domains**, add the domain and `www.` version; at the DNS provider, add a CNAME for each pointing to the `onrender.com` name, set to **DNS only** on Cloudflare (proxying it a second time can block Render's certificate and changes the visitor address the app reads from `CF-Connecting-IP`). Then add the domain to Supabase's Site URL and Redirect URLs.

The free service sleeps after 15 minutes without visitors, so the first visit afterwards waits about a minute. Its disk is wiped on restart, so run logs start over; uses and the 24-hour search cache are kept in Supabase. Sign-up and password-reset emails are sent through Brevo from `noreply@firmfinds.com` (set in Supabase's SMTP settings, not in code; their wording and look, in the site's logo and colors, are in `docs/emails/` with the steps to paste them into Supabase); the domain is authenticated in Brevo (DKIM) and has a DMARC record set to quarantine. Mail to `hello@`, `reports@` and `noreply@firmfinds.com` is forwarded to the project's Gmail by Cloudflare Email Routing.

**Uses left** protect the free Tavily credits and Lumen coins (a brief costs up to 15 credits and about 0.05 coins; Lumen refills 0.1 coins an hour). A prep sheet is one use, and each comes back 60 minutes after it started. Defaults, changeable as environment settings without code (see `pools_from_env` in `firmfinds/accounts/usage.py` for all of them): `USES_PER_HOUR_SIGNED_IN=6`, `USES_PER_HOUR_GUEST=3`, `USES_PER_HOUR_ALL_GUESTS=6` (all guests together), `USES_PER_HOUR_ALL=20` and `USES_PER_DAY_ALL=40` (everyone together), `USES_PER_DAY_ALL_GUESTS=20` (all guests together, so accounts keep half of each day), and `CREDIT_RESERVE=15` (nothing that searches starts when Tavily has fewer free credits left this month than one brief can spend; no credits are held back from guests, the owner 2026-11-19). Website lookups and their paid fallback search have their own, smaller pools. Links every brief cites are shared in the `shared_links` table for a month (see `firmfinds/research/shared_links.py`), so a repeat company costs about half the Tavily credits; `uv run python -m evals.shared_links "Company" website` measures it. At most 5 runs go at once (`MAX_RUNS_AT_ONCE`), one per person: an account across all its devices and tabs, a guest by network. `uv run python -m evals.parallel [accounts] [--real]` builds prep sheets for several pseudo accounts at once and prints their times and the server's peak memory (free with offline fakes; `--real` uses Lumen and today's cached searches). They also apply on your laptop; raise them in `.env` if they get in the way.

## Test

```
uv run pytest
uv run ruff check . && uv run ruff format --check .
npx prettier@3.3.3 --check "firmfinds/web/static/*.{js,css,html}"
```

Python follows ruff; the page's JavaScript, CSS and HTML follow Prettier (`.prettierrc.json`). Replace `--check` with `--write` to format them.

`uv run pytest` includes `tests/e2e/`, which uses the site as a person does: a real hidden Firefox (downloaded the first time) on the real page and server, covering prep sheets, saved sheets, the home page, accounts, settings, text pages, phones, the dashboard, limits and failures. Only outside services are faked (AI, search, job boards, Supabase's sign-in servers), and a test fails on any script error or any attempt to reach the internet. A failed test leaves a screenshot and a replayable trace in `runs/e2e-failures/`; open one with `uv run playwright show-trace <trace.zip>`. For only the fast tests, `uv run pytest -m "not e2e"`; to watch the browser, `uv run pytest tests/e2e --headed`; to try Chromium, `uv run pytest tests/e2e -o addopts="" --browser chromium`.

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

To plant 169 realistic fake bugs one at a time and check the tests catch each one (no API calls; about an hour and three quarters):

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
