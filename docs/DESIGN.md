# Design

Approved by the owner on 2026-10-13. This is the plan the code follows; update it when the design changes.

## Principles

- **Fixed workflow, not a free-roaming agent.** The graph's shape is decided in advance. The LLM is used only where judgment is needed (reading sources, writing, checking). Everything else is ordinary Python. This keeps runs cheap, predictable, and testable.
- **Facts before prose.** Analysts turn sources into structured, cited facts first. The writer may only use those facts.
- **Never invent.** Claims without a source are removed. Financial figures must come from a sourced fact. Missing data is shown as "Not publicly available."
- **$0 budget.** Gemini `gemini-3.5-flash-lite` free tier and Tavily free tier (1,000 credits/month). Only public company information is sent to either service.

## Expert roles (LLM calls)

| Role | Job | When |
|---|---|---|
| Analyst | Reads one section's sources and returns structured facts | Prototype |
| Writer | Turns facts into the brief; labels Growth potential as analysis; writes questions | Prototype |
| Discovery Expert | Turns search results into a short list of matching companies with reasons | Prototype (basic) |
| Fact-checker | Checks each financial and deal claim against its source | Milestone 2 |

## Research graph

```
 input: {company, website}
        │
 [1] fetch_profile ─── code + Tavily Extract (homepage, about page)
        │
 [2] plan_queries ──── code (query templates per section)
        │
        ├──► [3] search × ~6       parallel, Tavily Search (basic)
        │
 [4] select_sources ── code (dedupe, rank, cap at 10)
        │
 [5] extract_sources ─ code + Tavily Extract (full text)
        │
        ├──► [6] analyst × 4        parallel, LLM: Overview / Financials / News+Deals / People
        │
 [7] write_brief ───── LLM (Writer)
        │
 [8] check_brief ───── code checks (prototype); + LLM Fact-checker and gap-fill loop (milestone 2)
        │
 [10] finalize ─────── code (source list, dates, outdated flags)
```

Milestone 2 adds the conditional route after step 8: if problems remain and no retry has been used, run **[9] fill_gaps** (1–2 targeted searches) and go back to step 5. At most one loop.

### Nodes

| # | Node | LLM? | Input → Output | Tools |
|---|---|---|---|---|
| 1 | fetch_profile | No | company, website → official self-description (prevents researching the wrong company) | Tavily Extract |
| 2 | plan_queries | No | company, profile → ~6 queries; news queries limited to the past year | — |
| 3 | search | No | one query → results (url, title, snippet, score, date) | Tavily Search |
| 4 | select_sources | No | all results → ≤10 URLs, preferring official, recent, and varied sources | — |
| 5 | extract_sources | No | URLs → numbered sources with full text; failures skipped | Tavily Extract |
| 6 | analyst | Yes | one section's sources → facts: claim, source ids, date, reported/estimate; plus conflicts and unavailable items | Gemini, structured output |
| 7 | write_brief | Yes | facts → 7-section brief with [n] citations | Gemini |
| 8 | check_brief | No (prototype) | brief + facts → removes uncited claims and financial numbers not found in facts; records what was removed | — |
| 10 | finalize | No | brief + sources → final brief with source list, dates, ⚠ on sources older than 12 months | — |

### Brief sections

TL;DR · Financial transparency · Recent developments · Past business deals · Growth potential (analysis) · People to know · Questions to ask.

**People to know** lists names, titles, and links to official pages only, with no personal emails or phone numbers.

## Shared state

One record passes through the graph. Each node reads what it needs and adds its result. Parallel nodes append to lists instead of overwriting each other, and LangGraph's `Send` starts one copy per query or section.

```
company, website            input
profile                     step 1
queries                     step 2
search_results   (append)   step 3
sources                     steps 4–5
facts            (append)   step 6
brief                       steps 7–8, 10
removed_claims              step 8
credits_used, errors        every step
```

## Reliability and limits

- **Retries:** each API call is retried twice with growing waits on rate limits and server errors. A failed query is logged and skipped. A failed analyst leaves its section as "Couldn't research this section" instead of stopping the brief.
- **Per-brief limits:** at most 12 Tavily credits, 10 Gemini calls, and 2 minutes. If a limit is hit, the brief is written from what is available and says so.
- **Development cache:** Tavily responses are cached locally, so re-running the same company costs 0 credits. Tests use recorded fake responses and need no API keys.

## Logging (instead of LangSmith)

Each run writes a log to `runs/` (ignored by git): every step's name, start time, duration, input and output previews, Tavily credits, Gemini tokens, and errors with retry counts. Full source text goes in a separate file next to it. The terminal prints one line per step. LangSmith was skipped to avoid another account and any billing risk. It can be enabled later through `.env` without code changes.

## Discovery graph (basic, prototype)

```
criteria {industry, location, size, notes}
  → build 2–3 queries          code
  → Tavily Search × 2–3        parallel
  → Discovery Expert           LLM: companies + websites + why each matches; size marked "estimated"/"unknown" when unconfirmed
  → clean list                 code: dedupe, check website domains look valid, keep 5–8
  → short list
```

Separate from the research graph, because the user chooses which company to research. Milestone 2 adds a "Research this" button that passes `{company, website}` into the research graph. Cost: about 3 Tavily credits and 1 Gemini call per search.

## Phases

| Phase | Scope | Estimate |
|---|---|---|
| Prototype step 1 | Research graph (nodes 1–8, 10, code checks), terminal command, cache, run log, tests with fake APIs | ~2.5 h |
| Prototype step 2 | Discovery graph (basic), terminal command | ~1.5 h |
| Prototype step 3 | Local web page: research form with live progress and cited brief; discovery form with results list | ~1.5 h |
| Milestone 2 | LLM Fact-checker + gap-fill loop, "Research this" button | ~3 h |
| Milestone 3 | Saved briefs, history, Markdown/PDF export | ~3–4 h |
| Milestone 4 | Free hosting, sign-in (Supabase free), per-user monthly limit | ~4–5 h |
| Milestone 5 | Stripe test-mode billing, refresh with "what changed" | ~4 h |
| Milestone 6 | Error/empty states, mobile layout, test pass, classmate feedback | ~3–4 h |

Test companies: Datadog (datadoghq.com) for the prototype, then a private company (for example Ramp) to test estimates and missing figures.
