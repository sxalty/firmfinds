# Design

Approved by the owner on 2026-10-13. This is the plan the code follows; update it when the design changes.

## Principles

- **Fixed workflow, not a free-roaming agent.** The graph's shape is decided in advance. The LLM is used only where judgment is needed (reading sources, writing, checking). Everything else is ordinary Python. This keeps runs cheap, predictable, and testable.
- **Facts before prose.** Analysts turn sources into structured, cited facts first. The writer may only use those facts.
- **Never invent.** Claims without a source are removed. Financial figures must come from a sourced fact. Missing data is shown as "Not publicly available."
- **$0 budget.** Tavily free tier (1,000 credits/month) and a free AI: UIUC Lumen's open models (see AI provider). Only public company information is sent to these services.

## Code layout (updated 2026-11-08)

```
firmfinds/
  __main__.py   terminal commands (python -m firmfinds research | discover | serve)
  services.py   wires the real services together: the bundle every step receives
  core/         shared pieces: data shapes (models), Tavily search (search), run limits
                (budget), the run log, source numbering (sources), page text (pages),
                retrieval within a page (chunks), URLs, checks on visitors' text (text)
  research/     the brief workflow: graph, prompts, code checks, money amounts (amounts),
                current CEO (leaders), fact-check, evidence (hover quotes), the Wikipedia
                article (wikipedia), rendering the brief, reading pages ourselves (page_reader),
                what changed since the last brief (changes), what a saved brief keeps
                (history), update mode (update), shared links, problem reports (reports),
                and the dashboard's run summaries (run_stats)
  discovery/    finding companies (graph), website lookup, and website checks
  jobs/         job offers (finder), job sources (sources), companies' careers pages
                (careers_site)
  ask/          Ask your briefs (answer)
  ai/           asking the AI (language_model: shared helpers), Lumen (lumen),
                the ReAct agent loop (react), and its tools
  accounts/     sign-in tokens (sign_in), uses left per person (usage), reading limits from
                the environment and waits in words (limits), saved briefs (briefs),
                settings, saved jobs and companies (saved_items)
  web/          the FastAPI server (app) and the page (static/)
db/             the tables (schema.sql) and the website list (known_websites.sql), run in Supabase
```

`core` and `accounts` use nothing else in the app. The rest don't point one way:
`research` and `discovery` use each other (website visits one way, the search step the
other), `services.py` and `research` use each other, and `jobs` uses `discovery`.
`docs/OVERVIEW.md` lists who uses whom, walks one brief through these folders, and lists
where to change what.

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
 [1] fetch_profile ─── code: the app reads the company's own pages; meanwhile the
        │               Wikipedia article (Wikidata, website must match) for the overview
        │
 [2] plan_queries ──── code (query templates per section; no overview search
        │               when a Wikipedia article was found)
        │
        ├──► [3] search × 8–9      parallel, Tavily Search (basic)
        │
 [4] select_sources ── code (dedupe, rank, cap at 10)
        │
 [5] extract_sources ─ code: the app reads each page itself (page_reader)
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
| 1 | fetch_profile | No | company, website → homepage, about, partners, contact, and contact-us pages; partners and contact pages go to the People analyst only | Read by the app (Trafilatura), free |
| 2 | plan_queries | No | company → 9 queries, or 8 when a Wikipedia article replaces the overview search (two find partnership and sales contacts: emails, phone numbers, the partner program); news limited to the past year | — |
| 3 | search | No | one query → results (url, title, snippet, score, date) | Tavily Search |
| 4 | select_sources | No | all results → ≤10 URLs, preferring official, recent, and varied sources | — |
| 5 | extract_sources | No | URLs → numbered sources with full text; failures skipped | Read by the app (Trafilatura), never by Tavily |
| 6 | analyst | Yes (ReAct) | one section's sources → facts: claim, source ids, date, reported/estimate; plus conflicts and unavailable items. May search and read pages to fill gaps (see ReAct agents). | AI tool calls, Tavily Search/Extract |
| 7 | write_brief | Yes | facts → 7-section brief with [n] citations | AI (careful) |
| 8 | check_brief | No | brief + facts + contacts → moves source numbers the writer typed into the text ("[10]") into citations; removes uncited claims, financial numbers not found in facts, and any email or phone in the writer's text (noted under Reliability notes); quietly leaves out people without a title, and developments or deals without a date or whose year their source doesn't state (or isn't the article's own date); writes numeric dates in words; checks contact details (dropped ones are only logged) and adds team emails and phone lines the analyst missed | — |
| 9 | fact_check | Yes | brief + the passages its claims cite → supported / partly / not supported / contradicted per claim (see Fact-checker) | AI (check) |
| 10 | finalize | No | brief + sources → final brief with source list, dates, ⚠ on sources older than 12 months; marks market caps over 3 months old or undated; shows money as a number and a word ("$1.972 billion", `amounts.py`, display only) | — |
| 11 | expert_review | Yes | final brief + sources → scores (1–5) for accuracy, source support, completeness, relevance, clarity, decision usefulness; missing information; specific recommendations or "no changes needed". Runs after finalize so it cannot change the brief; recorded only in the run log, never shown to users. The verdict is set in code from whether there are recommendations. | AI (careful) |

### Brief sections

TL;DR · Financial transparency · Recent developments · Past business deals · Growth potential (analysis) · People to know · How to reach them · Questions to ask.

**People to know** shows one line per leader with the title exactly as a source states it; people without a stated title, or with a vague one like "leadership", are left out (show it or remove it). Titles written all in capitals or all in lowercase are shown in normal case; acronyms such as EMEA are kept. An `Email:` is added only when a source prints the person's own work email. **How to reach them** lists emails and phone numbers for partnerships, sales, and the main contact; several for one team form a sublist, and teams with none are left out (one line says so if nothing was found). Page links are not shown (the owner wanted contact details, not websites). Emails and phone numbers copy themselves when clicked ("Copied ✓"; the owner preferred this to Gmail and phone-app links). Phone numbers are shown as `+1 866 329 4466 (press 1 when it answers)`, without parentheses; local numbers are read in the country of the website's ending (.vn, .co.uk, .de; .com, .io, and .ai mean the US). Before any credits are spent, research opens the website and stops if it doesn't mention the company.

Contact details never come from the writer. The People analyst records them as structured `contacts` and `channels`; code also adds team emails (partners@, sales@, info@…) printed on the company's own pages, and phone lines printed on its homepage or contact pages (not other pages, which can list resellers' numbers), that the analyst missed. A country named just before a number says how to read it ("United Arab Emirates 8003663427" is a UAE number, not a US toll-free one), except names that are usually US states or first names (Georgia, New Jersey, Jordan); on a .com-style site, a number with no country code and no country named is left out when the page shows other countries' codes. A contact cites at most two sources. A phone line's team comes from the words next to it ("Sales", "Partner"); fax, press, investor, careers, and support lines are left out; other lines are named by country ("Phone (Sweden)", "Toll-free line"). A contact the analyst filed under the wrong team ("Partner WhatsApp" under Main contact) is moved by its label. `check_contacts` keeps a person's email only if a cited source prints it within 300 characters of their surname and it isn't a team mailbox; a channel email only if it uses the company's domain, appears on any page we read, and isn't for another team (press@, ir@, careers@, support@, and longer names such as hr-support@); a phone number only if it is valid and printed on the company's own site, never a person's own phone. Nothing is guessed or built from name patterns (option B, showing a company's email format from sites like LeadIQ, was declined). Any email or phone number in the writer's text is removed. Page cleanup keeps short lines with phone numbers and the label above them ("Sales"), and lines with emails or phone numbers from past the reading limit.

## ReAct agents (Yao et al., 2022)

Added 2026-10-13. Each agent alternates reasoning, acting (a tool call), and observing the result, in a bounded loop (`ai/react.py`). Every turn the model must call a tool: an action, whose `reason` argument is its recorded reasoning step, or the finish tool, whose arguments are its final structured answer.

| | Analysts | Expert reviewer |
|---|---|---|
| Tools | `SearchWeb`, `ReadPage` (1 credit each) | `ReadSource`, `FindInSources` (free), `SearchWeb` |
| Max tool calls | 3 | 4 |
| Min checks before finish is offered | 0 | 2 |
| Credit pool per brief | 3: 1 for the People analyst, then 2 shared by all four | 1 |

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

- **Retries:** each API call is retried twice with growing waits on rate limits and server errors. When the AI says it is overloaded ("503: high demand") or out of requests for the minute, calls wait 5, 15, then 30 seconds and try again while the run has time (two briefs once failed after spending their search credits). Errors shown to readers are in plain words ("the AI service was busy"); details stay in the run log. A failed brief says that trying again uses no more search credits, since searches are cached for 24 hours in Supabase, which survives the server sleeping (only there: Render's disk is wiped, so nothing is cached on it; without a database nothing is cached). A failed query is logged and skipped. A failed analyst leaves its section as "Couldn't research this section" instead of stopping the brief.
- **Per-brief limits:** at most 15 Tavily credits, 25 AI calls, and 150 seconds. If a limit is hit, the brief is written from what is available and says so.
- **Search cache:** Tavily responses are kept for 24 hours in Supabase (`search_cache`), so re-running the same company soon after costs almost nothing; runs without a database cache nothing. Tests use recorded fake responses and need no API keys.

## Logging (instead of LangSmith)

Each run writes a log to `runs/` (ignored by git): every step's name, start time, duration, input and output previews, Tavily credits, AI calls and tokens, and errors with retry counts. Full source text goes in a separate file next to it, and the expert review is also saved as readable `_review.md` (scores, gaps, recommendations, what it checked). After each run the terminal prints one line pointing to it. The review is internal: never in the brief or the web page. The terminal prints one line per step. LangSmith was skipped to avoid another account and any billing risk. It can be enabled later through `.env` without code changes.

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
  → [D7] estimate              LLM: headquarters, approximate size, and whether it is in the
                               area; then re-rank by area, size fit, product company
  → [D8] find websites         LLM: homepages for top companies without one
  → [D9] check sites           code: visit each homepage (public https only, as a browser) and
                               require the company name on the page; a redirect to another
                               company's domain is labeled "may have been acquired", a refusal
                               "blocked"; rank by size fit, product, site result
  → [D10] short list of up to 12 in three groups, each with "Named in" sources
```

**The model extracts, code judges.** Asked to find *and* judge (size, industry, exclusions) in one call, the model returned 0–5 companies; asked only to list what the sources name, it returned 19–25 consistently. So the expert never sees the size range, and each judgment is a separate step: code for size, location, duplicates, and websites; one focused model call each for "product or services" and "homepage". Reasons shown to the user are the sources that name the company, not model-written text. A website that fails the name check is not shown. When no source says what a company does, the classify step's plain-English summary is shown, marked ≈ (see "How estimates are shown"), so non-technical users can judge.

**AI estimates fill what sources don't say.** For niche, local searches the sources are articles and event pages that mention companies without saying where they are or how big; with no data, giants that only partner locally (Microsoft, John Deere) topped the list. The estimate step gives each company's headquarters, approximate size, coordinates, and whether it is in the area, marked ≈ wherever shown; a stated location or size always wins. The model reports only whether a company is in the area and its country; code decides same vs other country. Companies elsewhere in the same country rank after local ones and other countries last ("⚠ in another country"); see "Sorting discovery results" for the groups. If none are local, the list says so first.

**Size is a preference, not a filter.** Sources state size in brackets and often omit it, so companies outside the range are ranked lower and labeled, never hidden. Searches use the standard bracket that overlaps the range most.

Separate from the research graph, because the user chooses which company to research: each confirmed company has a "Research this" button on the web page (and a command in the terminal). Cost: about 3 Tavily credits (3 searches; the page read is free, by the app itself) and 4 AI calls per search; website visits are free.

## Web page (prototype step 3)

`firmfinds/web/app.py` (FastAPI) serves one page (`static/index.html`, `app.js`, `style.css`; no build step) with four tabs (Research, Find companies, Find jobs, Ask your briefs), each at its own address. Each run streams Server-Sent Events: `step` (the run log's steps translated into plain English, e.g. "Checking the finances"; the internal review is never shown), then `brief` or `companies`, `error`, and `done`. The research stream ends as soon as the brief is sent; the internal review finishes and the run is saved to `runs/` in the background.

- **One run per person** (`RunSlots`): an account across its devices and tabs, a guest by network, and at most `MAX_RUNS_AT_ONCE` (5) for everyone. A second search gets "Another search is still running", so free credits can't be spent twice.
- **Untrusted text:** the brief is escaped before Markdown conversion, only `https://` and in-page citation links survive, and images are dropped. Copyable emails and phone numbers are made only from text matching an email or the app's phone format. Discovery cards are built with text-only DOM calls.
- **Hover previews** (hovering feels faster than opening a tab or scrolling): hover or keyboard focus previews, clicking acts. A citation previews its source (title, site, flags) and the sentence from that source that best supports the claim (`supporting_quote`, word overlap), and clicking opens the source in a new tab. Labels (Reported, Estimate, Analysis…), progress steps, and discovery badges, size labels, and AI-summary notes explain themselves. Anything with a preview has a dotted underline. On touch screens the first tap previews and the second opens.
- **Website from the name** (`discovery/lookup.py`, users shouldn't have to go find the link): the website field is optional. Leaving the name field, or pressing Research with no website, calls `/api/website`. A well-known company is answered from the `known_websites` table (`discovery/known_websites.py`, 535 checked names, 2026-11-04): the same site every time, with no AI call and no use counted, and research skips its check that the page mentions the name for that exact company and site, since some big sites show bots a nearly empty page. Otherwise the model suggests up to 3 homepages (1 AI call), code visits each and keeps those that open and mention the name, and only if none do, one search ("{name} official website", 1 credit) gets the same check. One match fills the field with a ✓ note; several (e.g. Mercury: banking, marine, insurance) show as choices; none asks the user to type it. If nothing mentions the typed name but a site mentions the name the model gave instead (a misspelling: "Datadg" → Datadog), the page asks "Did you mean…?" with that company and a "Keep" option for niche companies; keeping the name asks for its website instead of looking it up again. This costs no extra requests and skips the fallback search. The user confirms before research spends ~10 credits, and research itself opens the website first and stops if it doesn't mention the company. A website belongs to the name it was entered for: changing the name clears it, including after a page reload restores old values. Lookups don't take a run slot. A fixed sequence, not an agent: the steps never change.
- **One citation per shared source:** when every item in a section cites the same source, the brief says "All from [n]" once under the heading instead of repeating it on each line.
- **Shared logic:** what each discovery card shows comes from `match_view`, also used by the terminal output, and saving a run is `save_research_run` / `save_discovery_run` for both.
- **States:** empty-field and bad-input messages next to the form, a live checklist with counts ("Searching the web (3 of 7)") and elapsed time, friendly errors (keys not set, free-tier limit, other failures), an empty-result suggestion, and results with Download / Copy for the brief and "Research this →" on confirmed discovery cards.

## Sorting discovery results

Up to 12 companies are sent to the page, local ones first. A **Sort by** menu reorders them instantly in the browser (no new search): Best match (the server's ranking), Closest first, Smallest first, Largest first, Most mentioned (named by the most sources). Unknown values sort last, ties keep the best-match order, and results are always in three groups, each sorted by the chosen option: verified companies in the area; "Based outside {location}" (verified, elsewhere); and "Couldn't confirm the website" (blocked, didn't open, redirected, not confirmed, or not found, wherever based), so the top of the list is what we could check (the owner chose groups with headlines over an "only my area" checkbox).

**Distance:** the estimate step gives latitude and longitude for each headquarters city and for the requested area, and code computes the straight-line distance (haversine). Checked against reference coordinates for 13 cities from Champaign to Budapest: no measurable error, well within the owner's 10–50 mile requirement. Remaining error comes from city-center-to-city-center distance and from the AI naming the wrong headquarters city, so it is labeled an AI estimate.

## How estimates are shown

Sourced facts show their source numbers ("201-500 [2]"); AI estimates start with a quiet "≈" ("≈ 11-50") that explains itself on hover, and one line above the results says what ≈ means. This replaced an "AI estimate, not from a source" label on every value, which the owner found demotivating for an AI product while keeping every estimate marked. Mouse hovers wait 1 second and close when the mouse leaves; clicking shows a preview at once and pins it open until a click elsewhere, Escape, or scrolling, and never closes it; keyboard focus shows it at once. Previews use the normal pointer cursor, not a "?". Citations on discovery cards preview the source's title and site.

## Source numbers

Sources get internal ids as they are collected, and only some are cited, so showing those ids made citations look random (Datadog: [2] [3] [1] [5] [10]…, and a Sources list with gaps). Briefs and discovery output now renumber for display with a `Citer`: the first source the reader meets is [1], the next new one [2], and the Sources list follows that order with no gaps. Discovery cards on the web page renumber whenever the sort changes. The run log records which display number is which source, and hover quotes are looked up by source URL, not number.

## Fact-checker

Step **[9] fact_check** runs after the code checks: for every cited claim in TL;DR, Financial transparency, Recent developments, Past business deals, and People to know, code picks the best-matching passages (each with its neighboring sentences) from the sources it cites, and one AI call judges each claim from those passages only. Its input starts with which company the brief is about (name, website, and the first TL;DR line), so a claim about a different organization with the same name (VNG AG, a German gas company, in VNG's brief) is not supported. The answer format asks for the reason before the verdict: with the verdict first, the model wrote "the passages do not state her current title" and still answered "supported". Each detail is checked separately: every number must belong to the same measure and period, a date needs its year in the passage, and a title must be held now at this company (not a past job). Verdicts: supported (kept), partly (kept, marked "⚠ Partly confirmed" after its citations), not supported or contradicted (removed, with the reason under Reliability notes). Removals get a second look (2026-11-07): the checker is asked again about only those claims, and a removal the second look does not repeat becomes "partly". If the call fails, the brief is kept and the problem noted. Cost: one AI call, no Tavily credits.

Passages reach the model marked as quoted page text, and the instructions say that text speaking about the check, and the model's own memory, aren't evidence. Each claim's passages are chosen to show its figures, years, names and titles (`claim_details` in `research/evidence.py`; the owner's structured query, 2026-11-04). The fact-checker has its own model, `beam-1.0`, with the writer's model as its backup.

**Measured 2026-11-04** (a passage comparison since removed, and `evals/lumen_pressure.py`; 593 real claims from saved briefs, 109 planted errors, 30 hard cases): `beam-1.0` caught 327 of 327 planted errors, removed 4.8% of real claims, flipped keep-or-remove on 2.2% between runs, and handled all 21 prompt injection tries; the previous model caught 325, removed 7.2%, flipped on 6.4%, and handled 19. Better instructions reduce prompt injection but can't rule it out, so this stays one layer among several. Structured passages cut details missing from what the checker sees from 176 to 19 on saved briefs, but real claims removed only from 8.1% to 7.2%.

**Earlier** (`evals/fact_check.py`, real Datadog sources, 9 true claims and 14 planted hallucinations: wrong figure, wrong growth rate, loss turned into income, wrong period, swapped figure, invented deal, real fact with the wrong source, wrong title, invented person, unsupported price, unsupported date, and three titles from earlier jobs): the latest 3 rounds (2026-10-15) caught 40/42 planted errors and kept 27/27 true claims. The misses were the unsupported date ("February 2022", a true date the source doesn't state), which the model sometimes accepts from its own knowledge; code now also checks dated items' years (step 8). Rounds vary: one earlier 3-round run missed 6. First version: 33/33 caught, 24/24 kept, on 11 planted errors. On a real Datadog brief it confirmed 17 of 18 claims and flagged one ("co-founder", where the source only says "prior to founding Datadog").

## AI provider (2026-10-21)

The app's AI is UIUC Lumen. It offers two calls (a structured answer, and a ReAct agent loop), described by the `LanguageModel` interface in `ai/language_model.py`, so tests swap in a fake. Lumen (NCSA) has an OpenAI-compatible API and open models; `ai/lumen.py` gives each step a job: **check** for the fact-checker, **careful** for the writer and reviewer, whose mistakes reach the reader, **answer** for Ask your briefs, and **fast** for everything else. Each job has an ordered list of models: a model that is removed, not acknowledged, missing, or whose answer doesn't fit our format is skipped for the next; a busy one is waited for, not skipped. The run log records which model answered each step.

Chosen by measurement (`evals/models.py`, then the fact-check set, replays and live briefs; the current lists are in `DEFAULT_MODELS`): check `beam-1.0` (see Fact-checker), careful `qwen3.6-35b-a3b`, fast `qwen3.8-flash`, answer `beam-1.0`. **Thinking is off**: it made Qwen answers 3x longer and briefs ran past the time limit, with no accuracy gain on the fact-check set. **Answers are schema-enforced** (`json_schema`): through tool calls, a model wrote questions as objects and invented a tag, and the brief was unreadable. A cited bullet can never be tagged "Not found in sources" (code clears it; a model did this to every TL;DR bullet). A Datadog brief on Lumen: 68 s, 18 AI calls, 3 Tavily credits, reviewer ran.

## Abuse and limits (2026-10-23)

A head-to-head review: an attacker (a Claude subagent working in its own copy) wrote tests from 13 security sources, and each failing test was fixed here, until neither its tests nor a final review pass found a way through. The sources: Denial of Wallet (Kelly et al. 2021; Dorsett et al. 2025), sponge examples (Shumailov et al. 2021), Engorgio (ICLR 2025), OverThink (2025), tool-calling amplification (2026), indirect prompt injection (Greshake et al. 2023), OWASP API Security 2023 (API4, API6) and LLM Top 10 2025 (LLM10), X-Forwarded-For spoofing CVEs (2025–2026), web race conditions (Kettle 2023), ReDoS (SoK 2024), fake-account research, and held-open connections.

- **Who is who.** A guest is a salted hash of the visitor's address from CF-Connecting-IP: requests reach Render through Cloudflare, which sets that header and rejects forged ones (checked live: HTTP 403). X-Forwarded-For can't be trusted: uvicorn's "trust the leftmost" let anyone claim a fresh address on every request (confirmed live), and its rightmost entry is one of Render's proxies, which changed between requests. Without CF-Connecting-IP (a laptop, the tests), the rightmost X-Forwarded-For entry or the connection is used. One address written differently (IPv4 in IPv6 form, spaces, one IPv6 /64) is one guest. Because addresses can still be shared or faked, per-guest limits are only for fairness: **all guests share one pool** (6 uses an hour), and guests can never use signed-in people's share.
- **What anyone may start** (`accounts/usage.py`, one lock around check and record): pools for uses, website lookups, and the lookups' paid fallback search, each per account, per guest, all guests, everyone per hour, all guests per day (half of the day's total), and everyone per day (40 uses), plus the Tavily credit reserve for anything that searches, and for guests the credits kept for accounts. Counted in Postgres, so restarts don't reset them. Answers from the list of well-known websites cost nothing, so they count toward none of these, with their own limit of 60 a minute per visitor. Testing on a laptop uses `evals/local_server.py`, which counts in memory, so it can't use up the live site's limits.
- **Runs.** One run per person (a double click can't spend twice) and at most 3 at once; a slot is always given back, even when a run fails.
- **AI work per call and per run.** Every answer stops at 8,000 tokens (Lumen confirmed it stops there); runs keep their credit pools, tool-call limits, 25 AI calls, and 150 seconds, which also bound what instructions hidden in a web page can make the agents do.
- **Text matching.** Patterns that read web pages are possessive or bounded; a test times every pattern in the app on hostile text.
- **Cheap routes.** "Uses left" is limited to 30 a minute per visitor (remembering at most 5,000 visitors), and the database uses a shared pool of at most 4 connections, so a flood of cheap requests can't use up Supabase's connections and stop everyone.
- **Pentest (2026-10-31).** Every finding got a failing test in `tests/security/` first. The brief's HTML holds only the tags the server makes: bare addresses become links only in text, never inside a tag (a Markdown link's address used to become an event handler). Every response carries a strict Content-Security-Policy (scripts only from this site and the hash-pinned Supabase script, no inline script or style), no framing, nosniff, HSTS, and a referrer policy; the API docs pages are off; request bodies over 64 KB are refused. Page visits open only plain `https://host` addresses (port 443, no sign-in details), and each visit has one 15-second limit for all of it, since a site sending a byte every few seconds never tripped the per-read timeout and held a run slot. A token naming the wrong algorithm for Supabase's key, or missing its expiry or account id, is a guest, not a server error. Company names and reports can't hold control or text-direction characters. The page's public database roles get no rights on any table (`db/schema.sql`; row-level security doesn't cover TRUNCATE). Tests run as on a fresh clone, never with the real `.env`, and fail if anything calls the real Tavily.
- **Security cycle (2026-11-09).** The first run of `docs/SECURITY_ROUTINE.md`, on an isolated copy, again with a failing test before each fix. One guest script could take all of a day's uses in 13 hours and the month's credits in 35, so all guests together now get half of each day's uses, and guests can't use the credits kept for accounts (10 for each day left in the month, plus one brief's worth, above the reserve; each midnight UTC releases a day's worth): a test runs a guest script for a month and an account is never refused. Problem reports have a limit for everyone together, since a visitor's own limit goes by an address that can be faked and the free database turns read-only at 500 MB. The script policy names the one Supabase file, not its whole CDN (an injected frame could load any package from there, checked in two browsers). API requests that another website made the browser send (`Sec-Fetch-Site: cross-site`) are refused before they run. API answers are `no-store`, questions to Ask travel in the request's body so they stay out of the server's logs, the database is reached with `sslmode=require`, and a source number inside a link's address no longer breaks the brief's markup.
- **Security cycle 2 (2026-11-11).** The areas the first cycle didn't cover. Two accounts and a guest were run against every private route on real SQL and nothing crossed between accounts; private routes also allow only 30 requests a minute per account, which limits guessing ids. Supabase's public keys are fetched with a 5-second wait (the library's 30 seconds would hold every signed-in request behind one fetch if Supabase hung), and a token from an anonymous Supabase sign-in is a guest, so the limits don't depend on that setting staying off.
- **Accepted risk:** someone creating many real email accounts. Each needs a confirmed email, and the everyone-per-hour and per-day caps bound the total; Supabase can add a free CAPTCHA (Cloudflare Turnstile) to sign-up if it happens.

## Phones and accessibility (2026-10-23)

Checked in a real browser at phone (390 px, light and dark), tablet, and desktop sizes by `evals/page_check.py`: no sideways scrolling, every control at least 44 px tall (Apple's and Google's minimum for a finger; links and copy buttons inside a sentence are exempt, as WCAG 2.5.8 allows), and no problems found by axe. On phones the main buttons span the form and sign-in fills the screen. A finished run folds its checklist into one line ("13 steps in 62s · Show the steps") so the result is right below; a failed run keeps it open. A "Skip to the form" link helps keyboard and screen-reader users, form errors are tied to their field, and every text colour meets WCAG AA contrast (4.5:1) in light and dark mode. `tests/web/test_page.py` keeps labels, button names, the 44 px rule, and contrast checked on every test run.

## Accounts and uses left (2026-10-22)

Sign-in happens between the page and Supabase (email and password, password reset; Google and GitHub buttons appear once switched on in Supabase), so the server never sees a password. After sign-in the page sends a token signed by Supabase; `accounts/sign_in.py` checks the signature with Supabase's public keys (ES256), and any missing, expired or unreadable token means a guest, never an error. Guests are known only by a salted hash of their network address.

`accounts/usage.py` decides whether a brief or company search may start (the owner's rules): each is one use from one pool; accounts get 6 an hour and guests 3; each use comes back 60 minutes after it started; at most 15 an hour for everyone; nothing starts when Tavily has fewer than 100 free credits left this month (read from Tavily's own counter, cached 5 minutes). Uses are rows in Postgres (`db/schema.sql`, plain SQL with psycopg; row-level security on with no rules, so the page's public key can't read them). If the database can't be reached, nothing starts and the page says so, which protects the credits. Emails come from Brevo through Supabase's SMTP settings.

## Testing (2026-10-22)

Every test runs offline with fake Tavily and AI services (`tests/fakes.py`), in a random order on every run (pytest-randomly), so hidden dependencies between tests show up. Besides example tests, four methods from recent research:

- **Property-based tests** (Hypothesis; Ravi and Coblenz, OOPSLA 2025, found such tests catch about 50 times more planted bugs than an average unit test): rules that hold for any input, e.g. form input is tidied or refused in plain words, checking a brief only removes and checking twice changes nothing, quotes come from their source, nobody gets more uses an hour than allowed. They found three real bugs: addresses with a stray bracket crashed URL parsing, "0" was accepted as a company size, and a "not found" line in People to know became a fake person.
- **Metamorphic tests** (Cho, Ruberto and Terragni 2025): where the right brief can't be known, related inputs must give related results: source order, an uncited source, how the name and website are typed, and the order the AI lists companies in must not change the result. They found that "Https://" (as phones capitalize it) was refused.
- **Fault injection**: every search timing out, an overloaded or garbage-answering AI, the database vanishing mid-run, a second click, 10,000-character, emoji and HTML names, odd sign-in headers. Each ends in plain words with the run slot given back.
- **Coverage-guided** (CoverUp, FSE 2025) and **mutation-guided** (Meta's ACH, FSE 2025) rounds: untested lines and branches got tests (95% → 98%), and surviving planted bugs (first `mutmut`, now the 55 targeted ones in `evals/mutants.py`) point at assertions to add. Mutation testing also exposed fakes that handed out shared objects, which made results depend on test order.

**End-to-end tests** (`tests/e2e/`, 2026-11-08): a real browser on the real page and server, one server and browser profile per test, in the style of Playwright's best practices (locators by role and label, waiting assertions, independent tests). Only outside services are faked; `fake_supabase.py` answers the page's real Supabase script, and the server checks a properly signed token. Any script error or attempt to reach the internet fails the test.

Quality checks kept at zero: ruff (including a complexity limit of 12 decisions per function), pyright (two LangGraph false alarms switched off with reasons), bandit (two reviewed web-address opens), and vulture.

## RAG (part A built 2026-10-27; part B built 2026-10-29)

The pipeline already writes only from what it retrieves from the web. (A) Retrieval within a brief, built without embeddings (add them only if measurements show matches that need meaning): whole pages are kept (up to 100,000 characters) and split into ~800-character chunks along headings (`core/chunks.py`). Analysts and the reviewer read a long page's opening (the first 6,000 characters, as before) plus the best chunk for each of their topic's sub-questions in turn (revenue, profit, cash, guidance…), within 2,500 more characters plus 5% of a longer page's length (up to 5,000). The fact-checker and hover quotes rank a whole page's sentences by BM25; job-title abbreviations match their written-out forms, figures match across units by their first 3 significant digits ("$1.28 billion" and a table's "$1,280"), and emails match exactly. Analyst routing still reads only the opening. Chosen by measurement over MMR diversity, pseudo-relevance feedback, and keeping a page's last chunk (a retrieval check since removed, 14 Datadog and Duolingo facts: analyst 4/14 → 10/14, fact-checker 4/14 → 14/14), and checked with 3 Datadog briefs per version (more leaders and fewer removed claims than the old code, about 23% more AI tokens; other differences within run-to-run noise or the writer's choice of figures). (B) Ask your briefs (`ask/answer.py`): built without embeddings or pgvector, in four steps. (1) A fast AI call turns the question into the companies it names, search words with synonyms, and example lines in a brief's wording, each starting with a brief's own label ("Profitability: net loss of $X"; "Outlook:" for goals, which "Strategic Goals:" missed); an empty plan is asked for once more. (2) Code picks up to 40 lines of the account's saved briefs (sourced facts only): each search (the words, and each example line) ranks the lines by BM25 on word stems ("settled" = "settlement"), and the rankings are merged by reciprocal rank fusion; lines from a year the question names come first; every matching company gives its best two lines, best-matching company first, and the rest go by rank. (3) The answer uses only those lines, with citations, and includes close matches saying what they were (a tender offer when asked who raised money); an answer left only in the model's notes (notes naming a company it read, but no sentences) is asked for once more. (4) Each sentence is fact-checked against the lines it cites. Steps 1 and 3 run at temperature 0, so a question gets the same answer each time. 3 AI calls (up to 5 with the retries), about 4,500 tokens, no Tavily credits. Measured 2026-11-13 on a frozen copy of 12 briefs and 31 questions (`evals/ask_briefs.py`, `evals/ask_cases.json`): right lines reaching the answer 63/71 → 68/71 with stems and the two turns (checked without AI by `tests/ask/test_ask_cases.py`); with the real AI, lines cited by the answer 62/71 → 63 and 65 in two rounds, and none of the 4 unanswerable questions answered; with the labels and a 31st question (goals), 70/74 lines reached without AI and 67 and 66 of 74 cited with it. Embeddings were considered (Lumen lists no embedding model; Gemini was removed on 2026-10-31) and not added: the misses left need meaning words can't carry ("expanding abroad" → a Swedish company buying in Brazil), and the answer model made the same call.

## Agent memory (dropped)

The company notebook was dropped on 2026-11-04 because update mode and shared links already reuse past research, and lessons from reviews on 2026-11-05. See Decisions in `PLAN.md`.

## Phases

| Phase | Scope | Estimate |
|---|---|---|
| Prototype step 1 ✅ | Research graph (nodes 1–8, 10, 11, code checks), terminal command, cache, run log, tests with fake APIs; added: expert reviewer, ReAct agents | ~2.5 h planned, ~5 h actual |
| Prototype step 2 ✅ | Discovery graph, terminal command | ~1.5 h planned, ~3 h actual |
| Prototype step 3 ✅ | Local web page: research and discovery with live progress; added: website lookup, hover previews, sorting, location and size estimates | ~1.5 h planned, ~5 h actual |
| Milestone 2 (mostly ✅) | ✅ LLM fact-checker; ✅ "Research this" button; ✅ trust and edge-case work (titles, dates, contact emails and phone numbers, other countries, misspelled names); fix loop acting on the expert review on hold (the owner chose to keep the fixed workflow) | ~3 h planned, ~8 h actual |
| Milestone 3 ✅ (v2.0) | ✅ Switch the AI to UIUC Lumen, version 1.0; ✅ online on Render; ✅ database and sign-in (Supabase) with uses per hour; ✅ renamed FirmFinds and code regrouped; ✅ test and quality round; ✅ phones and accessibility | ~14 h planned |
| Milestone 4 ✅ | Smarter briefs: retrieval within a brief (RAG part A) | ~3 h |
| Milestone 5 ✅ | ✅ Saved briefs and history; ✅ Ask your briefs (RAG part B); company notebook and comparison heatmap dropped | ~13 h |
| Milestone 6 ✅ | ✅ PDF export; ✅ saved companies (discovery shortlist); ✅ quality dashboard; revenue chart, timeline, map and lessons from reviews dropped | ~15 h |
| Long term | Running it as a product | — |

What is left is in `PLAN.md` under Next, and the reasons for each change are under Decisions.

Test companies: Datadog (datadoghq.com) for the prototype, then a private company (for example Ramp) to test estimates and missing figures.
