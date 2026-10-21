# Company Brief

An agentic research tool that turns a company name and website into a cited one-page brief before a sales call or internship conversation. Built with LangGraph, Tavily, and UIUC Lumen's open models (Gemini `gemini-3.5-flash-lite` as a backup setting), all free. See `docs/DESIGN.md` for how the workflow works.

## Setup

1. Install [uv](https://docs.astral.sh/uv/).
2. Install dependencies: `uv sync`
3. Copy `.env.example` to `.env` and add your free API keys:
   - `TAVILY_API_KEY` from https://app.tavily.com (1,000 free credits/month)
   - `LUMEN_API_KEY` from https://lumen.ncsa.illinois.edu (Profile → API keys; University
     of Illinois accounts). Acknowledge the models listed in `company_brief/ai_models.py`
     in your Lumen profile. Use one key per place the app runs.
4. The app uses UIUC Lumen's models. Gemini is kept as a backup: set `AI_PROVIDER=gemini`
   and `GOOGLE_API_KEY` from https://aistudio.google.com/apikey to use it instead. Fast steps (analysts, discovery,
   website lookup) and careful steps (writer, fact-checker, reviewer) each try an ordered
   list of models; change them with `LUMEN_FAST_MODELS` / `LUMEN_CAREFUL_MODELS`. To
   compare Lumen's models: `uv run python -m evals.models`.

## Use it in a browser

```
uv run python -m company_brief serve
```

Then open http://127.0.0.1:8000. Two tabs: **Research a company** (a name, and optionally the website, which it can find for you → a cited brief, with live progress) and **Find companies** (industry, location, size → up to 12 companies to sort, each with a "Research" button). If a name looks misspelled ("Datadg"), the page asks "Did you mean Datadog?" and lets you keep the name as typed. Before any credits are spent, the website is opened to check it mentions the company. In a brief, click an email or phone number to copy it. Only one search runs at a time, so the free credits can't be spent twice by accident. Use `--port` to pick another port.

## Run from the terminal

```
uv run python -m company_brief research "Datadog" datadoghq.com
```

A brief costs up to 15 Tavily credits (about 11 for the planned searches, plus up to 4 the ReAct agents may spend on their own) and about 10–18 AI calls (at most 25), so the free tier covers roughly 65 briefs a month. The app keeps AI calls under 14 a minute (Gemini's free limit), so back-to-back runs wait briefly instead of failing. Tavily responses are cached for 24 hours in `.cache/`, so repeating a run mostly reuses them. Each run writes a log (every step, including each agent's reasoning, tool calls, and stop reason, plus the internal expert review), the brief, its sources, and a readable `_review.md` of the internal expert review to `runs/`. The review is for the developer only and never appears in the brief.

### Find companies to research

```
uv run python -m company_brief discover --industry "B2B SaaS" --location "Minnesota Twin Cities" --size 100-200
```

Returns up to 12 companies named in web sources: those in your area first, then elsewhere, then those whose website couldn't be confirmed. Each has its website check, location, distance, and size (from a source, or marked ≈ as an AI estimate), and the command to research it. Size is optional and only ranks results; it can be a range (`100-200`) or open-ended (`500+`, `under 50`). A search costs about 4 Tavily credits and 4 AI calls.

## Put it online (Render)

Live at **https://company-brief-e8r7.onrender.com**. The app runs on Render's free plan as one web service that serves both the page and the API (`render.yaml`).

Render deploys `main` from GitHub on every push.

1. Sign in at https://render.com with GitHub and install Render on your own account, for the copy only.
2. New → Blueprint → choose the copy. Render reads `render.yaml`, which pins Python and uv with `PYTHON_VERSION` and `UV_VERSION`.
3. When asked, paste `TAVILY_API_KEY` and a Lumen key made just for the server (`LUMEN_API_KEY`). They're stored in Render, never in git.
4. Wait for the first deploy (a few minutes), then open the `onrender.com` link.

The free service sleeps after 15 minutes without visitors, so the first visit afterwards waits about a minute. Its disk is wiped on restart, so run logs, the search cache and the usage counts start over.

**Usage limits** protect the free Tavily credits and Lumen coins (a brief costs up to 15 credits and about 0.05 coins; Lumen refills 0.1 coins an hour). Defaults, changeable as Render environment settings without code: `BRIEFS_PER_VISITOR_PER_DAY=3`, `BRIEFS_PER_HOUR=4` and `BRIEFS_PER_DAY=10` (for everyone together), `DISCOVERIES_PER_DAY=10`, `LOOKUPS_PER_HOUR=60`. They also apply on your laptop; raise them in `.env` if they get in the way.

## Test

```
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

Tests use fake Tavily and AI services, so they need no API keys.

To measure the fact-checker on real sources with 20 planted hallucinations and 10 true claims (uses about one AI call per round, no Tavily credits):

```
uv run python -m evals.fact_check 3
```

To check contact details (emails and phone numbers) on real websites, using the app's own cleaning and checking code (about 10–17 Tavily credits per set, cached for 24 hours; no Gemini). `main` covers 27 countries; `emerging` covers 20 fast-growing tech countries from StartupBlink's 2026 index plus Latin America, Eastern Europe, and Africa:

```
uv run python -m evals.contacts main
uv run python -m evals.contacts emerging
```

To plant 55 realistic fake bugs one at a time and check the tests catch each one (no API calls; several minutes):

```
uv run python -m evals.mutants
```

To re-run the last steps (writer, checks, fact-checker) of the latest saved brief of each company with today's rules, and flag anything a reader would find wrong (2 AI calls per company, no Tavily credits):

```
uv run python -m evals.replay 15
```
