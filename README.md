# Company Brief

An agentic research tool that turns a company name and website into a cited one-page brief before a sales call or internship conversation. Built with LangGraph, Gemini (`gemini-3.5-flash-lite`), and Tavily, all on free tiers. See `docs/DESIGN.md` for how the workflow works.

## Setup

1. Install [uv](https://docs.astral.sh/uv/).
2. Install dependencies: `uv sync`
3. Copy `.env.example` to `.env` and add your free API keys:
   - `GOOGLE_API_KEY` from https://aistudio.google.com/apikey
   - `TAVILY_API_KEY` from https://app.tavily.com (1,000 free credits/month)

## Use it in a browser

```
uv run python -m company_brief serve
```

Then open http://127.0.0.1:8000. Two tabs: **Research a company** (a name, and optionally the website, which it can find for you → a cited brief, with live progress) and **Find companies** (industry, location, size → up to 12 companies to sort, each with a "Research" button). Only one search runs at a time, so the free credits can't be spent twice by accident. Use `--port` to pick another port.

## Run from the terminal

```
uv run python -m company_brief research "Datadog" datadoghq.com
```

A brief costs up to 15 Tavily credits (about 11 for the planned searches, plus up to 4 the ReAct agents may spend on their own) and about 10–15 Gemini calls (at most 25), so the free tier covers roughly 65 briefs a month. The app keeps Gemini under 14 calls a minute, so back-to-back runs wait briefly instead of failing. Tavily responses are cached for 24 hours in `.cache/`, so repeating a run mostly reuses them. Each run writes a log (every step, including each agent's reasoning, tool calls, and stop reason, plus the internal expert review), the brief, its sources, and a readable `_review.md` of the internal expert review to `runs/`. The review is for the developer only and never appears in the brief.

### Find companies to research

```
uv run python -m company_brief discover --industry "B2B SaaS" --location "Minnesota Twin Cities" --size 100-200
```

Returns up to 12 companies named in web sources: those in your area first, then elsewhere, then those whose website couldn't be confirmed. Each has its website check, location, distance, and size (from a source, or marked ≈ as an AI estimate), and the command to research it. Size is optional and only ranks results. A search costs about 4 Tavily credits and 4 Gemini calls.

## Test

```
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

Tests use fake Tavily and Gemini services, so they need no API keys.

To measure the fact-checker on real sources with 11 planted hallucinations (uses about one free Gemini call per round, no Tavily credits):

```
uv run python -m evals.fact_check 3
```
