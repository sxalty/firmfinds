# FirmFinds

Paste a job you've picked and get a cited prep sheet in about two minutes. Live at **https://firmfinds.com**. Built with FastAPI, LangGraph, Tavily and UIUC Lumen's open models, on free tiers.

- [`docs/OVERVIEW.md`](docs/OVERVIEW.md): map of the code, how one prep sheet flows through it, where to change what.
- [`docs/DESIGN.md`](docs/DESIGN.md): how the research workflow works.
- [`docs/SECURITY_ROUTINE.md`](docs/SECURITY_ROUTINE.md): the repeating security check.
- `PLAN.md`: current state, next steps, decisions.

## Setup

1. Install [uv](https://docs.astral.sh/uv/), then `uv sync`.
2. Copy `.env.example` to `.env` and add:
   - `TAVILY_API_KEY` from https://app.tavily.com (1,000 free credits a month)
   - `LUMEN_API_KEY` from https://lumen.ncsa.illinois.edu (Profile → API keys). Acknowledge the models listed in `firmfinds/ai/lumen.py` in your Lumen profile. Use one key per place the app runs.
3. Optional, for accounts and limits that survive restarts: in a free Supabase project's SQL Editor run `db/schema.sql`, then `db/known_websites.sql`, and set `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL` (session pooler) and `GUEST_SALT`. Without them everyone is a guest and uses are counted in memory.

## Run

```
uv run uvicorn firmfinds.web.app:app        # http://127.0.0.1:8000, as Render runs it
uv run python -m evals.local_server         # same, but uses counted in memory: safe with the live DATABASE_URL
```

## Deploy

Render deploys `main` from GitHub on every push.

For a new Render service: New → Blueprint → `sxalty/firmfinds`; paste `TAVILY_API_KEY`, a server-only `LUMEN_API_KEY`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY` and `DATABASE_URL` (Render generates `GUEST_SALT`), then add `ADMIN_USER_IDS` under the service's Environment, since `render.yaml` doesn't list it. For the domain, add a CNAME to the `onrender.com` name set to **DNS only** in Cloudflare, and add the domain to Supabase's Site URL and Redirect URLs.

Outside the code: emails go through Brevo from `noreply@firmfinds.com` (Supabase SMTP settings; templates in `docs/emails/`), and mail to `hello@`, `reports@` and `noreply@` is forwarded by Cloudflare Email Routing. Limits are environment settings; see `pools_from_env` in `firmfinds/accounts/usage.py`.

## Test

```
uv run pytest                                   # everything, including browser tests in tests/e2e/
uv run pytest -m "not e2e"                      # fast tests only
uv run ruff check . && uv run ruff format --check .
npx prettier@3.3.3 --check "firmfinds/web/static/*.{js,css,html}"
uv run --with pyright pyright
uv run --with bandit bandit -q -r firmfinds
uv run --with vulture vulture firmfinds --min-confidence 80
```

Tests fake Tavily, the AI and Supabase, so they need no keys. A failed browser test leaves a trace in `runs/e2e-failures/` (`uv run playwright show-trace <trace.zip>`). Database tests run with `TEST_DATABASE_URL` set to a throwaway database, never the live one.

Evaluations (`evals/`):

| Command | What it checks | Cost |
| --- | --- | --- |
| `uv run python -m evals.mutants` | 169 planted bugs, each must be caught (~1¾ h; run alone) | free |
| `uv run --with playwright --with axe-playwright-python python -m evals.page_check` | every screen at phone to desktop sizes, accessibility | free |
| `uv run python -m evals.replay_checks` | what a change to the code checks does to saved briefs | free |
| `uv run python -m evals.fact_check 3` | fact-checker on planted hallucinations | Lumen |
| `uv run python -m evals.prep_talk [check]` | talking points and questions on planted errors | free / Lumen |
| `uv run python -m evals.replay 15` | re-runs the last steps of saved briefs | Lumen |
| `uv run python -m evals.lumen_pressure load\|hard 3` | Lumen under load and on trick cases | Lumen |
| `uv run python -m evals.models` | compares Lumen's models | Lumen |
| `uv run python -m evals.parallel [accounts] [--real]` | several accounts at once, times and memory | free / Tavily |
| `uv run python -m evals.shared_links "Notion" notion.so` | credits saved by shared links | ~13 Tavily credits |
| `uv run python -m evals.known_websites` | the well-known websites list | Lumen + Tavily |
| `uv run --no-project --python 3.12 --with pgserver --with httpx python evals/load_test.py 10,25,50` | people at once on Render-sized limits | free |
