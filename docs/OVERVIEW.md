# FirmFinds: code overview

A map for someone opening the code for the first time: what each folder does, how one
prep sheet travels through it, and where to change what. The reasons behind each design
choice are in `DESIGN.md`; the history and plan are in `PLAN.md`.

## The app in one paragraph

You paste a job's link or its whole posting. The server reads it into fixed fields
(company, role, team, skills, pay, location, deadline), keeping only what the posting
states, and finds the company's website. Then, if you have a use left, it researches the
company: it opens the company's own website, searches the web with Tavily, picks the best
pages, and has AI analysts (UIUC Lumen's models) turn them into facts, each tied to the
pages that state it. An AI writer turns the facts into a one-page brief, and code checks and
an AI fact-checker remove anything the sources don't support. The brief is never shown on
its own: code cuts the prep sheet ("pack" in the code) from it, a company snapshot, people
to know, and talking points and questions that code and an AI check keep to the sheet's own
facts, plus the company's values and interview steps from its own pages. The interview
parts come first (2026-11-19). The page shows the sheet with numbered
citations. The old site's four tools (Research a company, Find companies, Find jobs, Ask
your briefs) were removed on 2026-11-17; they're on the `archive/old-tools` branch.

## Folders

```
firmfinds/
  __main__.py   the terminal command: python -m firmfinds serve
  web/          the FastAPI server: create_app putting it together (app.py), what every
                route shares, such as who is asking and the stores (server.py), the
                addresses the page calls, one file per area (routes/), running a sheet
                and streaming its progress (runs.py), the sheet as safe HTML
                (sheet_html.py), and each page's title, the headers and the request limits
                (pages.py); and the page (static/: index.html with the top bar, menu, sign-in
                and Settings; home.html, the home page's content; app.js for the page's
                addresses, the server and a run's progress, then settings.js, sheet.js (a
                sheet's tools), menu.js (the side lists and Menu), hover.js, find.js and
                accounts.js (signing in; it starts the page); prep.js for Prep for a job;
                practice.js for the practice interview; home.js, which moves Prep for a
                job's section into the home page; band.js, the dotted bands' moving lens;
                display-settings.js, which applies the reader's display settings before
                the page is drawn; style.css, about.html, legal.html, not-found.html;
                dashboard.js for admins)
  accounts/     who is asking (sign_in.py), uses left per person (usage.py), reading a limit
                from the environment and writing a wait in words (limits.py), and what an
                account keeps: the company research behind its sheets (briefs.py), prep
                sheets ("packs") newest first (prep_packs.py), settings (settings.py)
  research/     the company research workflow (graph.py), the AI's instructions (prompts.py),
                code checks (checks.py), money amounts shown as a number and a word
                (amounts.py), dates in a line (dates.py), which CEO is current (leaders.py),
                the capitals in a company's name (naming.py), the AI fact-checker
                (fact_check.py), hover quotes (evidence.py), turning the brief into text
                (render.py), reading pages ourselves (page_reader.py), what a saved brief keeps
                for later runs (history.py), update mode (update.py), everyone's shared links
                (shared_links.py), the company's Wikipedia article for the overview
                (wikipedia.py), and the dashboard's run summaries (run_stats.py)
  discovery/    finding a company's website: lookup (lookup.py), well-known companies'
                websites (known_websites.py), website visits (websites.py)
  jobs/         a posting's JSON from Greenhouse, Lever, Ashby, SmartRecruiters and Workday,
                and its pay (sources.py)
  prep/         Prep for a job: reading a posting into fixed fields (posting.py), cutting the
                pack from a brief and keeping its talking points to its facts (pack.py), the
                company's values and interview steps from its own pages (company_pages.py),
                feedback on practice interview answers (practice.py)
  ai/           asking the AI (language_model.py: shared helpers), Lumen and its models
                (lumen.py), the agent loop (react.py) and the agents' tools (tools.py)
  core/         shared pieces: data shapes (models.py), Tavily (search.py) and its shared
                24-hour cache (shared_searches.py), per-run limits (budget.py), the run log
                (run_log.py), every step of a run named once with its AI models and
                progress line (steps.py), source numbering (sources.py), page text (pages.py),
                retrieval within a page (chunks.py: chunks, BM25 ranking, what each reader sees),
                URL helpers (urls.py), and checks on visitors' text and word stems (text.py)
  services.py   wires the real services together: the bundle every step receives (search, AI,
                budget, log), built from the keys in .env
tests/          the same folders as firmfinds/, plus fakes.py (offline Tavily and AI) and e2e/
                (a real browser on the real page)
evals/          checks against real services: fact-checker set, prep talking points
                (prep_talk.py), replays, models, fake bugs, the page in a real
                browser, Lumen under pressure (lumen_pressure.py), the website list
                (known_websites.py), shared links (shared_links.py), how many people the site
                holds (load_test.py), several accounts at once (parallel.py); saved briefs for
                tests (prep_briefs/); and the laptop's start command (local_server.py)
db/             the tables (schema.sql) and the website list (known_websites.sql), run in
                Supabase
```

How the folders use each other (checked 2026-11-30): `core` uses nothing else in the app,
and `accounts` uses only `core`. `ai` uses `core`, and names `services.py` in a type hint.
`research` uses `accounts`, `ai`, `core`, `discovery` (reading pages safely, a homepage's
address, names compared alike) and `services.py`, and names `prep` in one type hint
(`run_stats.py`); `discovery` uses `core`, `research` (the website lookup's instructions
to the AI) and `services.py`, so the two use each other. `jobs` uses only `discovery`
(opening pages safely); `prep` uses `ai`, `core`, `discovery`, `jobs`, `research` and
`services.py`. `services.py` builds the bundle from `ai`, `core`, `discovery` and
`research`, which in turn use it. `web` uses everything.

## The research behind a sheet, step by step

This runs inside step 5 of the next table, when the company has no recent brief.

| # | Where | What happens |
|---|---|---|
| 1 | `research/graph.py` → `research_input` | The company's name and website are checked (`clean_company_name`, `clean_website`); bad input gets a plain 400 message |
| 2 | `web/runs.py` → `begin_run` | A run slot (`RunSlots`): one run per person, at most `MAX_RUNS_AT_ONCE` (5) in all; `accounts/usage.py` → `Usage.refusal` says why not when no use is left (uses left, everyone's hourly cap, Tavily credits), recording nothing yet |
| 3 | `web/runs.py` → `check_unless_listed`, then `research/graph.py` → `check_website_belongs` | Unless the company and website are on the list of well-known companies, the website is opened (`discovery/websites.py`) and must mention the company. Only then is the use recorded (`Usage.try_start`); a website that doesn't mention it costs a website lookup instead, and the page opens the website box |
| 4 | `research/graph.py` (LangGraph) | Steps 1–10: read the company's home and about pages, plan searches, search, choose sources, read them, four analysts in parallel, write, code checks, fact-check, render |
| 5 | `web/runs.py` → `stream_run` | Each step is streamed to the page as it happens ("Checking the finances"); the brief is saved for an account and handed to the prep sheet |

The run log (every step's input, output, time and cost) is saved to `runs/` by
`core/run_log.py`. On Render that folder is wiped on restart.

## One prep sheet, step by step

| # | Where | What happens |
|---|---|---|
| 1 | `web/static/prep.js` | The page's one box holds a link or the whole posting; it sends whichever it is to `POST /api/prep/posting` |
| 2 | `prep/posting.py` → `read_posting` | A careers board's JSON, else the page's own job block, else the page's words; one AI call points at the rest and code keeps only what the posting states. Counted as a website lookup |
| 3 | `web/runs.py` → `ReadPostings` | The fields are kept under a random token for an hour, tied to the person who read them, and shown on the page |
| 4 | `web/static/prep.js` | The company's website is found (`GET /api/website`), then `GET /api/prep?posting=<token>…` starts the run |
| 5 | `web/routes/prep.py` → `prep`, then `web/runs.py` → `prep_work` | One use. An account's brief on the company under a day old is reused; otherwise `research_work` runs as for a brief (update mode included) and its brief is turned into the pack instead of being shown |
| 6 | `prep/company_pages.py` → `company_pages` | Two searches limited to the company's domain (P5a), its own pages read for free, and one AI call that picks values and interview steps, kept only when their quote is on the page (P5b) |
| 7 | `prep/pack.py` → `build_pack` | Snapshot, news and people (the leader closest to the team, and the CEO) cut from the brief's lines; the pages' lines cite them as new sources; talking points, questions they may ask, and questions to ask written (P2) from those and the posting's own lines (`job_lines`) at the title's level (`level_of`), filtered by `why_dropped` and `why_trimmed`, checked by `checked_talk` (P3) |
| 8 | `web/sheet_html.py` → `pack_html` | The pack as HTML: the fields the posting states with click-to-copy and one line naming the rest, the cited sections rendered like a brief with hover quotes (the page's own words for values and steps) |
| 9 | `accounts/prep_packs.py` | Saved for an account (one per job, newest first); a guest's stays in the browser (`prep.js`), and the server holds it 10 minutes in case they sign in while it's built (`GuestSheets` in `web/runs.py`) |

## Where to change what

| To change… | Edit |
|---|---|
| What the AI is told to do | `research/prompts.py`, and for a sheet's talking points `prep/pack.py` |
| Which AI models do which job | `ai/lumen.py` (`DEFAULT_MODELS`), or `LUMEN_CHECK_MODELS` / `LUMEN_FAST_MODELS` / `LUMEN_CAREFUL_MODELS` in `.env` |
| A step's name, which job's models answer it, or its progress line | `core/steps.py` |
| A rule that removes or tidies brief lines | `research/checks.py` (`judge_bullet`, `tidy_bullet`) |
| When sources name different CEOs | `research/leaders.py` (`review_ceos`) |
| The capitals in a brief's title | `research/naming.py` (`name_as_written`) |
| How the brief looks as text | `research/render.py` |
| Uses per hour and day, and the credit reserve | environment settings (`USES_PER_HOUR_SIGNED_IN`, …); the rules are in `accounts/usage.py` |
| The page's wording or layout | `web/static/index.html`, `home.html`, the scripts (`app.js`, the six split from it, `prep.js`, `practice.js`, `home.js`, `band.js`), `style.css` |
| Privacy and Terms, the page for a missing address | `web/static/legal.html`, `not-found.html` |
| Each address's title and description, the sitemap, robots.txt | `TOOL_PAGES` in `web/pages.py` |
| About | `web/static/about.html` |
| The home page around Prep for a job (its box and results are moved into it) | `web/static/home.html`, `home.js`, the end of `style.css` |
| The "⚠ Partly confirmed" mark | `research/render.py` (`UNCONFIRMED_MARK`) and its hover text in `web/sheet_html.py` |
| The words a brief's Markdown is written with (its headings, labels and notes) | `research/render.py`; `prep/pack.py` and `web/sheet_html.py` read them back from there |
| Which missing figures a brief lists | `research/render.py` (`with_core_figures`) |
| A new web address the page calls | a file in `web/routes/` (one per area), listed in `create_app` (`web/app.py`) |
| Searches per brief, time limit | `research/graph.py` (constants at the top) and `core/budget.py` |
| What the AI is told about a posting, and the checks on its answer | `prep/posting.py` (`POSTING_SYSTEM`, `stated`, `pay_stated`, `deadline_stated`) |
| Which talking points and questions stay in a prep pack | `prep/pack.py` (`why_dropped`, `TALK_CHECK_SYSTEM`); measure with `evals/prep_talk.py` |
| Which leaders a role's team brings first | `prep/pack.py` (`TEAM_AREAS`) |
| What a pack shows from the brief | `prep/pack.py` (`does_and_money`, `growth_lines`, `news_lines`, `notes_about`) |
| How a job title's level is read | `prep/pack.py` (`level_of`) |
| The database tables | `db/schema.sql` (run the change in Supabase's SQL Editor) |
| A well-known company's website | a row of `known_websites` in Supabase, and `db/known_websites.sql` so a rebuild keeps it |

## Words used in the code

- **Posting:** one job's fixed fields (`Posting` in `prep/posting.py`); empty means the posting
  doesn't state it.
- **Pack:** what the page calls a prep sheet (renamed 2026-11-17), cut from a brief for one
  posting; its **facts** are the brief lines it shows, numbered for the AI that writes the
  talking points.
- **Brief:** the cited company research a sheet is cut from; kept for an account (the
  `saved_briefs` table) so its next sheet at that company is cheaper, never shown on its own.
- **Use:** one prep sheet. Each comes back 60 minutes after it started.
- **Source:** a web page the brief may cite, numbered as found; the reader sees them
  renumbered 1, 2, 3 in reading order (`Citer` in `render.py`).
- **Fact:** one statement an analyst found, with the ids of the sources that state it.
- **Bullet:** one line of the brief, with its sources and an optional label ("Reported",
  "Estimate", "Not found in sources").
- **Step:** one node of a workflow; each is one row in the run log, and every one is named
  once in `core/steps.py`.
- **Services:** the bundle of outside connections (search, AI, budget, log) that every
  step receives (`services.py`), so tests can swap in fakes (`tests/fakes.py`).
- **Fast / careful / check models:** Lumen models for many reading calls, for the writer
  and the talking points, and for the fact-checker (`ai/lumen.py`); each step's kind is in
  `core/steps.py`.

## Testing in one minute

`uv run pytest` runs everything offline with fake services, in a random order each time.
Tests live next to their folder's name (`tests/research/` for `firmfinds/research/`).
Besides ordinary example tests there are rule-based (`test_properties.py`), consistency
(`tests/research/test_metamorphic.py`) and failure (`tests/web/test_faults.py`) tests; the
README lists the extra quality checks (coverage, type checker, security, unused code, and
fake bugs planted by `evals/mutants.py`). Whole journeys through the real routes are in
`tests/web/test_journeys.py`, what the page's scripts keep a copy of in
`tests/web/test_same_in_both.py`, plain messages when a service fails in
`tests/web/test_plain_failures.py`, and what the live database code asks for in
`tests/accounts/test_database_queries.py`.
