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
| Analyst (ReAct) | Reads one section's sources, searches to fill gaps, returns structured facts | Prototype |
| Writer | Turns facts into the brief; labels Growth potential as analysis; writes questions | Prototype |
| Discovery Expert | Turns search results into a short list of matching companies with reasons | Prototype (basic) |
| Expert reviewer (ReAct) | Critiques the finished brief as a small startup owner would, after checking sources; log only | Prototype |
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
        ├──► [6] analyst × 4        parallel, ReAct agents: Overview / Financials / News+Deals / People
        │
 [7] write_brief ───── LLM (Writer)
        │
 [8] check_brief ───── code checks (prototype); + LLM Fact-checker and gap-fill loop (milestone 2)
        │
 [10] finalize ─────── code (source list, dates, outdated flags)
        │
 [11] expert_review ── ReAct agent (Expert reviewer), result goes to the run log only
```

The analysts' ReAct loops replaced the planned milestone 2 **[9] fill_gaps** node: each analyst fills its own gaps. Milestone 2 may still add a loop that acts on the expert review's recommendations.

### Nodes

| # | Node | LLM? | Input → Output | Tools |
|---|---|---|---|---|
| 1 | fetch_profile | No | company, website → homepage, about, company, partners, and contact pages (up to 5 pages cost 1 credit); partners and contact go to the People analyst only | Tavily Extract |
| 2 | plan_queries | No | company → 7 queries (one finds partner, integration, and sales pages); news limited to the past year | — |
| 3 | search | No | one query → results (url, title, snippet, score, date) | Tavily Search |
| 4 | select_sources | No | all results → ≤10 URLs, preferring official, recent, and varied sources | — |
| 5 | extract_sources | No | URLs → numbered sources with full text; failures skipped | Tavily Extract |
| 6 | analyst | Yes (ReAct) | one section's sources → facts: claim, source ids, date, reported/estimate; plus conflicts and unavailable items. May search and read pages to fill gaps (see ReAct agents). | Gemini tool calls, Tavily Search/Extract |
| 7 | write_brief | Yes | facts → 7-section brief with [n] citations | Gemini |
| 8 | check_brief | No | brief + facts + contacts → removes uncited claims, financial numbers not found in facts, contact details their sources don't show, and any email or phone in the writer's text; records what was removed | — |
| 10 | finalize | No | brief + sources → final brief with source list, dates, ⚠ on sources older than 12 months | — |
| 11 | expert_review | Yes | final brief + sources → scores (1–5) for accuracy, source support, completeness, relevance, clarity, decision usefulness; missing information; specific recommendations or "no changes needed". Runs after finalize so it cannot change the brief; recorded only in the run log, never shown to users. The verdict is set in code from whether there are recommendations. | Gemini |

### Brief sections

TL;DR · Financial transparency · Recent developments · Past business deals · Growth potential (analysis) · People to know · How to reach them · Questions to ask.

**People to know** shows one line per leader: name, the title exactly as a source states it (or "title not found in sources"), and source, then `Profile link:` and `Email:`, each a value with its source or "not found in sources" (collapsed to one "Profile link and email: not found in sources" when both are missing). The writer's caveats don't repeat items already shown as "not found" bullets. **How to reach them** lists the company's partnerships, integrations/marketplace, and sales channels (official pages or role emails like partners@), each with its source or "Not found in sources". Press and investor relations are left out: they reach communications and shareholder teams, not buyers or partners (they remain useful as sources).

Contact details never come from the writer. The People analyst records them as structured `contacts` and `channels`, and `check_contacts` keeps one only if it names a person and a cited source shows it exactly: a profile URL must be a cited page (or appear in one) that names the person; a person's email must appear in a cited source within 300 characters of their surname; a channel must be on the company's own domain. Nothing is guessed or built from name patterns, and phone numbers are never shown. Any email or phone number in the writer's text is removed, and removal notes never repeat the removed value. Page cleanup keeps `mailto:` and LinkedIn links so they can be cited.

## ReAct agents (Yao et al., 2022)

Added 2026-10-13. Each agent alternates reasoning, acting (a tool call), and observing the result, in a bounded loop (`react.py`). Every turn the model must call a tool: an action, whose `reason` argument is its recorded reasoning step, or the finish tool, whose arguments are its final structured answer.

| | Analysts | Expert reviewer |
|---|---|---|
| Tools | `SearchWeb`, `ReadPage` (1 credit each) | `ReadSource`, `FindInSources` (free), `SearchWeb` |
| Max tool calls | 3 | 4 |
| Min checks before finish is offered | 0 | 2 |
| Credit pool per brief | 3, shared by all four | 1 |

Stopping conditions: the model calls finish; or the tool-call limit is reached, or less than 25 seconds remain, after which only finish is offered for one last turn; or that forced turn fails, after which a one-shot call runs as a fallback. Exact repeat actions and replies with no tool call are refused and still count. A tool that runs out of credits returns that as its observation. Credits are reserved atomically before each call and refunded for cache hits and failures, so parallel agents cannot overspend. `FindInSources` shows at most 2 matches per source (10 total) so later sources are not hidden. New pages get unique source numbers from a shared registry, because the analysts run in parallel.

The run log records each agent's turns (reason, action, arguments, observation preview) and its stop reason.

The reviewer judges from a small startup owner's point of view (buying signals, decision makers beyond the CEO/CFO, fit, how the company buys). It classifies each gap as `missed_in_sources`, `not_searched`, or `likely_not_public`; the last becomes a question to ask, not a fault. If the model gives no recommendations, code builds them from its own findings (scores of 3 or below, and fixable gaps), then sets the verdict from the recommendations.

## Shared state

One record passes through the graph. Each node reads what it needs and adds its result. Parallel nodes append to lists instead of overwriting each other, and LangGraph's `Send` starts one copy per query or section.

```
company, website            input
profile                     step 1
queries                     step 2
search_results   (append)   step 3
sources                     steps 4–5
facts            (append)   step 6
extra_sources    (append)   step 6 (pages the analysts found)
brief                       steps 7–8, 10
removed_claims              step 8
review                      step 11 (log only)
credits_used, errors        every step
```

## Reliability and limits

- **Retries:** each API call is retried twice with growing waits on rate limits and server errors. A failed query is logged and skipped. A failed analyst leaves its section as "Couldn't research this section" instead of stopping the brief.
- **Per-brief limits:** at most 14 Tavily credits, 25 Gemini calls, and 150 seconds. If a limit is hit, the brief is written from what is available and says so.
- **Development cache:** Tavily responses are cached locally, so re-running the same company costs 0 credits. Tests use recorded fake responses and need no API keys.

## Logging (instead of LangSmith)

Each run writes a log to `runs/` (ignored by git): every step's name, start time, duration, input and output previews, Tavily credits, Gemini tokens, and errors with retry counts. Full source text goes in a separate file next to it, and the expert review is also saved as readable `_review.md` (scores, gaps, recommendations, what it checked). After each run the terminal prints one line pointing to it. The review is internal: never in the brief or the web page. The terminal prints one line per step. LangSmith was skipped to avoid another account and any billing risk. It can be enabled later through `.env` without code changes.

## Discovery graph (prototype)

```
criteria {industry, location, size (optional)}
  → [D1] plan queries          code: plain, size bracket ("51-200 employees"), "top startups"
  → [D2] search × 3            parallel Tavily Search (reuses the research search node)
  → [D3] read list pages       Tavily Extract of the top 4 results, keeping links to other sites
  → [D4] Discovery Expert      LLM: list EVERY company the sources name (up to 25) with only
                               what sources state (does, location, employees, website)
  → [D5] shortlist             code: dedupe, drop uncited and obvious service firms
                               ("consult", "agency"…), rank by size fit, location, website
  → [D6] classify              LLM: product company, services firm, or unclear; services dropped
  → [D7] find websites         LLM: homepages for top companies without one
  → [D8] check sites           code: visit each homepage (public https only, as a browser) and
                               require the company name on the page; a redirect to another
                               company's domain is labeled "may have been acquired", a refusal
                               "blocked"; rank by size fit, product, site result
  → [D9] short list of up to 8, each with "Named in" sources and a research command
```

**The model extracts, code judges.** Asked to find *and* judge (size, industry, exclusions) in one call, Gemini Flash-Lite returned 0–5 companies; asked only to list what the sources name, it returned 19–25 consistently. So the expert never sees the size range, and each judgment is a separate step: code for size, location, duplicates, and websites; one focused model call each for "product or services" and "homepage". Reasons shown to the user are the sources that name the company, not model-written text. A website that fails the name check is not shown. When no source says what a company does, the classify step's plain-English summary is shown, labeled "AI summary, not from a source", so non-technical users can judge.

**Size is a preference, not a filter.** Sources state size in brackets and often omit it, so companies outside the range are ranked lower and labeled, never hidden. Searches use the standard bracket that overlaps the range most.

Separate from the research graph, because the user chooses which company to research; each confirmed company shows the command to research it. Milestone 2 adds a "Research this" button. Cost: about 4 Tavily credits (3 searches + 1 page read) and 3 Gemini calls per search; website visits are free.

## Phases

| Phase | Scope | Estimate |
|---|---|---|
| Prototype step 1 ✅ | Research graph (nodes 1–8, 10, code checks), terminal command, cache, run log, tests with fake APIs; added: expert reviewer, ReAct agents | ~2.5 h planned, ~5 h actual |
| Prototype step 2 | Discovery graph, terminal command | ~1.5 h planned, ~3 h actual |
| Prototype step 3 | Local web page: research form with live progress and cited brief; discovery form with results list | ~1.5 h |
| Milestone 2 | LLM Fact-checker, fix loop acting on the expert review, "Research this" button (gap filling is already done by the ReAct analysts) | ~3 h |
| Milestone 3 | Saved briefs, history, Markdown/PDF export | ~3–4 h |
| Milestone 4 | Free hosting, sign-in (Supabase free), per-user monthly limit | ~4–5 h |
| Milestone 5 | Stripe test-mode billing, refresh with "what changed" | ~4 h |
| Milestone 6 | Error/empty states, mobile layout, test pass, classmate feedback | ~3–4 h |

Test companies: Datadog (datadoghq.com) for the prototype, then a private company (for example Ramp) to test estimates and missing figures.
