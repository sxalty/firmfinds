# Company Brief

An agentic research tool that turns a company name and website into a cited one-page brief before a sales call or internship conversation. Built with LangGraph, Gemini (`gemini-3.5-flash-lite`), and Tavily, all on free tiers. See `docs/DESIGN.md` for how the workflow works.

## Setup

1. Install [uv](https://docs.astral.sh/uv/).
2. Install dependencies: `uv sync`
3. Copy `.env.example` to `.env` and add your free API keys:
   - `GOOGLE_API_KEY` from https://aistudio.google.com/apikey
   - `TAVILY_API_KEY` from https://app.tavily.com (1,000 free credits/month)

## Run

```
uv run python -m company_brief research "Datadog" datadoghq.com
```

A brief costs up to 14 Tavily credits (about 10 for the planned searches, plus up to 4 the ReAct agents may spend on their own) and about 10–25 Gemini calls, so the free tier covers roughly 70 briefs a month. Tavily responses are cached for 24 hours in `.cache/`, so repeating a run mostly reuses them. Each run writes a log (every step, including each agent's reasoning, tool calls, and stop reason, plus the internal expert review), the brief, its sources, and a readable `_review.md` of the internal expert review to `runs/`. The review is for the developer only and never appears in the brief.

### Find companies to research

```
uv run python -m company_brief discover --industry "B2B SaaS" --location "Minnesota Twin Cities" --size 100-200
```

Returns up to 8 companies named in web sources, each with its checked website, location and size as the sources state them, and the command to research it. Size is optional and only ranks results. A search costs about 4 Tavily credits and 3 Gemini calls.

## Test

```
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

Tests use fake Tavily and Gemini services, so they need no API keys.
