# FirmFinds: code overview

A map for someone opening the code for the first time: what each folder does, how one
brief travels through it, and where to change what. The reasons behind each design
choice are in `DESIGN.md`; the history and plan are in `PLAN.md`.

## The app in one paragraph

You type a company name (and optionally its website). The server checks you have a use
left, opens the company's own website, searches the web with Tavily, picks the best
pages, and has AI analysts (UIUC Lumen's models) turn them into facts, each tied to the
pages that state it. An AI writer turns the facts into a one-page brief; code checks and an
AI fact-checker remove anything the sources don't support; the page shows the brief with
numbered citations. "Find companies" works the same way, but lists companies matching an
industry, location, and size instead. "Find jobs" lists remote jobs from Himalayas, or one
company's jobs from its own careers page, with no keys, AI, or Tavily credits. "Prep for a
job" reads one job posting into fixed fields, researches its company as a brief does, and
cuts a prep pack from that brief: a snapshot, people to know, talking points and questions
that code and an AI check keep to the pack's own facts, and the company's other open roles.

## Folders

```
firmfinds/
  __main__.py   terminal commands: python -m firmfinds research | discover | serve
  web/          the FastAPI server (app.py) and the page (static/: index.html, app.js, prep.js
                for Prep for a job, home.html and home.js for the new home page on trial at
                /new, the one page that shows it, style.css, legal.html, not-found.html)
  accounts/     who is asking (sign_in.py), uses left per person (usage.py), reading a limit
                from the environment and writing a wait in words (limits.py), and what an
                account keeps: saved briefs (briefs.py), prep sheets ("packs") newest first
                (prep_packs.py), settings (settings.py), saved jobs and companies with their
                cards (saved_items.py), past runs of the two search tools (past_searches.py)
  research/     the brief workflow (graph.py), the AI's instructions (prompts.py), code checks
                (checks.py), money amounts shown as a number and a word (amounts.py), which CEO is current
                (leaders.py), the AI fact-checker
                (fact_check.py), hover quotes (evidence.py),
                turning the brief into text (render.py), reading pages ourselves
                (page_reader.py), what changed since the last brief (changes.py), what a saved
                brief keeps for later runs (history.py), update mode (update.py), everyone's
                shared links (shared_links.py), the company's Wikipedia article for the
                overview (wikipedia.py), problem reports (reports.py), and the dashboard's
                run summaries (run_stats.py)
  discovery/    the company-finding workflow (graph.py), website lookup (lookup.py), well-known
                companies' websites (known_websites.py), website visits (websites.py)
  jobs/         job offers: what was asked, levels and salaries (finder.py), the job sources
                (sources.py), and a company's own careers pages (careers_site.py)
  prep/         Prep for a job: reading a posting into fixed fields (posting.py), cutting the
                pack from a brief and keeping its talking points to its facts (pack.py), the
                company's other open roles (roles.py)
  ask/          Ask your briefs: answers from an account's saved briefs only (answer.py)
  ai/           asking the AI (language_model.py: shared helpers), Lumen and its models
                (lumen.py), the agent loop (react.py) and the agents' tools (tools.py)
  core/         shared pieces: data shapes (models.py), Tavily (search.py) and its shared
                24-hour cache (shared_searches.py), per-run limits (budget.py), the run log
                (run_log.py), source numbering (sources.py), page text (pages.py),
                retrieval within a page (chunks.py: chunks, BM25 ranking, what each reader sees),
                URL helpers (urls.py), and checks on visitors' text (text.py)
  services.py   wires the real services together: the bundle every step receives (search, AI,
                budget, log), built from the keys in .env
tests/          the same folders as firmfinds/, plus fakes.py (offline Tavily and AI)
evals/          checks against real services: fact-checker set, contacts, replays, models, fake
                bugs, the page in a real browser, Lumen under pressure (lumen_pressure.py),
                the website list (known_websites.py), shared links (shared_links.py), how many
                people the site holds (load_test.py); and the laptop's start command
                (local_server.py)
db/             the tables (schema.sql) and the website list (known_websites.sql), run in Supabase
```

How the folders use each other (checked 2026-10-31): `core` and `accounts` use nothing
else in the app. `ai` uses `core` and `services.py` (for its types). `research` uses
`accounts`, `ai`, `core`, `discovery` (website visits) and `services.py`; `discovery` uses
`ai`, `core`, `research` (the search step and its input-error type) and `services.py`, so
the two use each other. `prep` uses `ai`, `core`, `discovery`, `jobs`, `research` and
`ask` (its word stems). `services.py` builds the bundle from `ai`, `core`, `discovery` and
`research`, which in turn use it. `jobs` uses `core`, `discovery` and `research`; `ask` uses
`accounts`, `core`, `research` and `services.py`; `web` uses everything.

## One brief, step by step

| # | Where | What happens |
|---|---|---|
| 1 | `web/static/app.js` | The page sends `GET /api/research?company=…&website=…`, with the sign-in token if signed in |
| 2 | `web/app.py` → `research_input` | The name and website are checked (`research/graph.py`: `clean_company_name`, `clean_website`); bad input gets a plain 400 message |
| 3 | `web/app.py` → `begin_run` | A run slot (`RunSlots`): one run per person, at most `MAX_RUNS_AT_ONCE` (5) in all; `accounts/usage.py` → `Usage.try_start` records the use or says why not (uses left, everyone's hourly cap, Tavily credits) |
| 4 | `web/app.py` → `check_unless_listed`, then `research/graph.py` → `check_website_belongs` | Unless the company and website are on the list of well-known companies, the website is opened (`discovery/websites.py`) and must mention the company |
| 5 | `research/graph.py` (LangGraph) | Steps 1–11: read the company's pages, plan searches, search, choose sources, read them, four analysts in parallel, write, code checks, fact-check, render, internal review |
| 6 | `web/app.py` → `stream_run` | Each step is streamed to the page as it happens ("Checking the finances"), then the brief's HTML |

The run log (every step's input, output, time and cost) is saved to `runs/` by
`core/run_log.py`. On Render that folder is wiped on restart.

## One prep pack, step by step

| # | Where | What happens |
|---|---|---|
| 1 | `web/static/prep.js` | The page's one box holds a link or the whole posting; it sends whichever it is to `POST /api/prep/posting` |
| 2 | `prep/posting.py` → `read_posting` | A careers board's JSON, else the page's own job block, else the page's words; one AI call points at the rest and code keeps only what the posting states. Counted as a website lookup |
| 3 | `web/app.py` → `ReadPostings` | The fields are kept under a random token for an hour, tied to the person who read them, and shown on the page |
| 4 | `web/static/prep.js` | The company's website is found (`GET /api/website`), then `GET /api/prep?posting=<token>…` starts the run |
| 5 | `web/app.py` → `prep`, `prep_work` | One use. An account's brief on the company under a day old is reused; otherwise `research_work` runs as for a brief (update mode included) and its brief is turned into the pack instead of being shown |
| 6 | `prep/pack.py` → `build_pack` | Snapshot, news and people cut from the brief's lines; talking points and questions written (P2) from those and the posting's own lines (`job_lines`) at the title's level (`level_of`), filtered by `why_dropped` and `why_trimmed`, checked by `checked_talk` (P3) |
| 7 | `prep/roles.py` → `open_roles` | Up to 5 other openings from the careers-page reader (P4), read while step 6 runs |
| 8 | `web/app.py` → `pack_html` | The pack as HTML: the fields the posting states with click-to-copy and one line naming the rest, the cited sections rendered like a brief with its hover quotes, the open roles when any were read |
| 9 | `accounts/prep_packs.py` | Saved for an account (one per job, newest first); a guest's stays in the browser (`prep.js`) |

## Where to change what

| To change… | Edit |
|---|---|
| What the AI is told to do | `research/prompts.py` (and `discovery/graph.py` for company finding) |
| Which AI models do which job | `ai/lumen.py` (`DEFAULT_MODELS`), or `LUMEN_CHECK_MODELS` / `LUMEN_FAST_MODELS` / `LUMEN_CAREFUL_MODELS` in `.env` |
| A rule that removes or tidies brief lines | `research/checks.py` (`judge_bullet`, `tidy_bullet`) |
| When sources name different CEOs | `research/leaders.py` (`review_ceos`) |
| The capitals in a brief's title | `research/naming.py` (`name_as_written`) |
| How the brief looks as text | `research/render.py` |
| Uses per hour and day, credit reserve, credits kept from guests | environment settings (`USES_PER_HOUR_SIGNED_IN`, …); the rules are in `accounts/usage.py` |
| The page's wording or layout | `web/static/index.html`, `app.js`, `style.css` |
| Privacy and Terms, the page for a missing address | `web/static/legal.html`, `not-found.html` |
| Each address's title and description, the sitemap, robots.txt | `TOOL_PAGES` in `web/app.py` |
| About, and the sample brief given once as a past brief | `web/static/about.html`, `web/sample_brief.md` |
| The new home page on trial at /new, the one page with Prep for a job (its box and results are moved into it) | `web/static/home.html`, `home.js`, the end of `style.css` |
| The "⚠ Partly confirmed" mark | `research/render.py` (`UNCONFIRMED_MARK`) and its hover text in `web/app.py` |
| Which missing figures a brief lists | `research/render.py` (`with_core_figures`) |
| A new web address the page calls | `web/app.py` → `create_app` |
| Searches per brief, time limit | `research/graph.py` (constants at the top) and `core/budget.py` |
| What the AI is told about a posting, and the checks on its answer | `prep/posting.py` (`POSTING_SYSTEM`, `stated`, `pay_stated`, `deadline_stated`) |
| Which talking points and questions stay in a prep pack | `prep/pack.py` (`why_dropped`, `TALK_CHECK_SYSTEM`); measure with `evals/prep_talk.py` |
| Which leaders a role's team brings first | `prep/pack.py` (`TEAM_AREAS`) |
| What a pack shows from the brief | `prep/pack.py` (`does_and_money`, `growth_lines`, `news_lines`, `notes_about`) |
| How a job title's level is read, job search limits | `jobs/finder.py` (`LEVEL_WORDS`); the `"jobs"` pool in `accounts/usage.py` |
| The database tables | `db/schema.sql` (run the change in Supabase's SQL Editor) |
| A well-known company's website | a row of `known_websites` in Supabase, and `db/known_websites.sql` so a rebuild keeps it |

## Words used in the code

- **Posting:** one job's fixed fields (`Posting` in `prep/posting.py`); empty means the posting
  doesn't state it.
- **Pack:** what the page calls a prep sheet (renamed 2026-11-17), cut from a brief for one
  posting; its **facts** are the brief lines it shows, numbered for the AI that writes the
  talking points.
- **Use:** one brief, one prep sheet, or one company search. Each comes back 60 minutes after it started.
- **Source:** a web page the brief may cite, numbered as found; the reader sees them
  renumbered 1, 2, 3 in reading order (`Citer` in `render.py`).
- **Fact:** one statement an analyst found, with the ids of the sources that state it.
- **Bullet:** one line of the brief, with its sources and an optional label ("Reported",
  "Estimate", "Not found in sources").
- **Step:** one node of a workflow; each is one row in the run log.
- **Services:** the bundle of outside connections (search, AI, budget, log) that every
  step receives (`services.py`), so tests can swap in fakes (`tests/fakes.py`).
- **Fast / careful / check models:** Lumen models for many reading calls, for the writer
  and reviewer, and for the fact-checker (`ai/lumen.py`).

## Testing in one minute

`uv run pytest` runs everything offline with fake services, in a random order each time.
Tests live next to their folder's name (`tests/research/` for `firmfinds/research/`).
Besides ordinary example tests there are rule-based (`test_properties.py`), consistency
(`tests/research/test_metamorphic.py`) and failure (`tests/web/test_faults.py`) tests; the
README lists the extra quality checks (coverage, type checker, security, unused code, and
fake bugs planted by `evals/mutants.py`). Whole journeys through the real routes are in
`tests/web/test_journeys.py`, plain messages when a service fails in
`tests/web/test_plain_failures.py`, and what the live database code asks for in
`tests/accounts/test_database_queries.py`.
