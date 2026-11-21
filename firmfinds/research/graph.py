"""The research graph: company name + website in, cited brief out.

See docs/DESIGN.md for the diagram. Each node reads what it needs from the
shared state and returns only the fields it changes.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send
from pydantic import BaseModel

from firmfinds.ai.language_model import plain_error
from firmfinds.ai.react import AgentTool
from firmfinds.ai.tools import web_tools
from firmfinds.core.chunks import focus
from firmfinds.core.models import (
    RESEARCH_GROUPS,
    AnalystFindings,
    Brief,
    Bullet,
    ClaimChecks,
    ResearchGroup,
    ResearchState,
    SearchQuery,
    SearchResult,
    Source,
    reading_questions,
)
from firmfinds.core.pages import MAX_PAGE_CHARS, MAX_SOURCE_CHARS, readable_text
from firmfinds.core.run_log import StepRecord, preview
from firmfinds.core.text import has_control_characters
from firmfinds.core.urls import (
    PRIMARY_FINANCIAL_HOSTS,
    domain_of,
    is_official,
    is_weak_financial_source,
    on_host,
)
from firmfinds.discovery.websites import homepage
from firmfinds.research.amounts import with_standard_amounts
from firmfinds.research.checks import (
    check_brief,
    check_financial_summary,
    facts_with_strong_sources,
    lead_with_newest_revenue,
    missing_headlines,
)
from firmfinds.research.fact_check import (
    after_second_look,
    apply_checks,
    claims_to_check,
    evidence_text,
    marked_for_removal,
    unchecked_count,
)
from firmfinds.research.leaders import review_ceos
from firmfinds.research.naming import name_as_written
from firmfinds.research.prompts import (
    FACT_CHECK_SYSTEM,
    WRITER_SYSTEM,
    analyst_system,
)
from firmfinds.research.render import Citer, render_markdown
from firmfinds.research.update import (
    UPDATE_SOURCES_PER_GROUP,
    UPDATE_TOOL_CALLS,
    UPDATED_GROUPS,
    reused_findings,
    reused_sources,
    update_queries,
)
from firmfinds.services import Services

MAX_WEB_SOURCES = 11
# How each research group is named to readers ("Couldn't research the finances section").
SECTION_NAMES = {
    "overview": "company overview",
    "financials": "finances",
    "news_deals": "news and deals",
    "people": "people",
}
MIN_SOURCES_PER_GROUP = 2
OFFICIAL_BONUS = 0.3
MIN_SECONDS_FOR_LLM = 20
MAX_ANALYST_TOOL_CALLS = 3
# Pages read from the company's own site in step 1, for every analyst. Its partners and
# contact pages went with contact details (2026-11-19: no prep sheet showed them).
PROFILE_PATHS = ("", "about")
# A page found for one group also goes to another group's analyst when its text mentions
# that group's topics: Datadog's market cap was on a page found by the overview search,
# so the financials analyst never saw it.
GROUP_KEYWORDS: dict[ResearchGroup, re.Pattern] = {
    "financials": re.compile(
        r"annual revenue|net income|operating income|free cash flow",
        re.IGNORECASE,
    ),
    "news_deals": re.compile(r"\bacquir|acquisition|partnership with", re.IGNORECASE),
    "people": re.compile(
        r"\b(CEO|CFO|CTO|COO|CRO|CMO)\b|chief \w+ officer|vice president|head of",
        re.IGNORECASE,
    ),
}


# ----- Input validation -----


class InvalidInput(ValueError):
    pass


class WrongWebsite(InvalidInput):
    """The website opened, and the company's name isn't on it: maybe another company's."""


def clean_company_name(raw: str) -> str:
    name = " ".join(raw.split())
    if not name:
        raise InvalidInput("Enter a company name.")
    if len(name) > 100:
        raise InvalidInput("Company names must be 100 characters or fewer.")
    if has_control_characters(name):
        raise InvalidInput("Company names can only contain letters, numbers, and punctuation.")
    return name


def clean_website(raw: str) -> str:
    """Accept 'datadoghq.com' or a full URL; return 'https://datadoghq.com'."""
    if site := homepage(raw):
        return site
    raise InvalidInput(f"“{raw}” doesn't look like a website, e.g. datadoghq.com.")


# ----- Nodes -----


def fetch_profile(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[1] Read the company's own pages (home, about), so we research the right company.
    Meanwhile, look up its Wikipedia article for the overview (research/wikipedia.py)."""
    services = runtime.context
    urls = [f"{state['website']}/{path}".rstrip("/") for path in PROFILE_PATHS]
    with services.log.step("1 fetch_profile", urls) as step:
        if state.get("previous"):
            step.output = "skipped: updating the last brief"
            return {"profile_pages": {}, "company": name_as_written(state["company"], [])}
        with ThreadPoolExecutor(max_workers=1) as pool:
            article = pool.submit(wikipedia_source, state, services)
            try:
                pages = services.search.extract(urls, step)
            except Exception as error:
                step.error = f"{type(error).__name__}: {error}"
                references = article.result()
                return {
                    "profile_pages": {},
                    "reference_sources": references,
                    "company": company_as_written(state["company"], {}, references),
                    "errors": [f"Couldn't read the company website: {plain_error(error)}"],
                }
            references = article.result()
        pages = {url: readable_text(text, MAX_PAGE_CHARS) for url, text in pages.items()}
        pages = {url: text for url, text in pages.items() if text}
        step.output = f"{len(pages)} pages read: {list(pages)}"
        if references:
            step.output += f"; Wikipedia: {references[0].url}"
        company = company_as_written(state["company"], pages, references)
        if company != state["company"]:
            step.output += f"; name written as {company}"
    return {"profile_pages": pages, "reference_sources": references, "company": company}


def company_as_written(name: str, pages: dict[str, str], references: list[Source]) -> str:
    """The name in the capitals the company's pages and its Wikipedia article use."""
    return name_as_written(name, [*pages.values(), *(source.content for source in references)])


def wikipedia_source(state: ResearchState, services: Services) -> list[Source]:
    """The company's Wikipedia article as a source for the overview analyst only, or none.
    A failed lookup never stops a brief: it is researched as before."""
    if services.find_article is None:
        return []
    with services.log.step("1 wikipedia", state["company"]) as step:
        try:
            article = services.find_article(state["company"], state["website"])
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return []
        step.output = article.url if article else "no matching article"
    if article is None:
        return []
    return [
        Source(
            id=0, url=article.url, title=article.title, groups=["overview"], content=article.text
        )
    ]


def latest_results_query(name: str, this_year: int | None = None) -> SearchQuery:
    """A search for this year's figures: the undated searches can stop at an older annual
    report (Notion's $600M where a source had $865M, Zalo's parent FY2024 with FY2025 out)."""
    year = this_year or date.today().year
    return SearchQuery(
        group="financials",
        query=f"{name} latest revenue results {year - 1} {year}",
        time_range="year",
    )


def plan_queries(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[2] Build search queries from templates. No LLM needed. Searches for funding,
    valuation and market cap, and for partnership and sales contacts, went with those
    parts of the brief (2026-11-19: no prep sheet showed them)."""
    name = state["company"]
    latest_results = latest_results_query(name)
    queries = [
        SearchQuery(group="overview", query=f"{name} company products customers business model"),
        SearchQuery(
            group="financials", query=f"{name} annual revenue net income fiscal year results"
        ),
        latest_results,
        SearchQuery(group="news_deals", query=f"{name} news", topic="news", time_range="year"),
        SearchQuery(group="news_deals", query=f"{name} acquisition partnership deal"),
        SearchQuery(group="people", query=f"{name} leadership team CEO CFO executives"),
    ]
    shared = state.get("shared_links", [])
    # Groups with links from a brief in the last month aren't searched again, except for
    # the latest results, which a month-old link can't show.
    covered = {link.group for link in shared}
    if previous := state.get("previous"):
        queries = update_queries(name, previous)
    elif shared:
        queries = [q for q in queries if q.group not in covered or q == latest_results]
    skip_overview = runtime.context.article_replaces_overview_search
    if not previous and state.get("reference_sources") and skip_overview:
        # The Wikipedia article describes the company: no overview search (1 credit).
        queries = [q for q in queries if q.group != "overview"]
    with runtime.context.log.step("2 plan_queries", name) as step:
        step.output = "; ".join(q.query for q in queries)
        if shared and not previous:
            step.output += f"; reused {len(shared)} saved links for {sorted(covered)}"
    if previous:
        return {"queries": queries, "findings": [reused_findings(previous)]}
    if shared:
        return {"queries": queries, "search_results": shared}
    return {"queries": queries}


def send_searches(state: ResearchState) -> list[Send]:
    """Start one copy of the search node per query; they run in parallel."""
    return [Send("search", {"query": query}) for query in state["queries"]]


class SearchTask(TypedDict):
    query: SearchQuery


def search(task: SearchTask, runtime: Runtime[Services]) -> dict:
    """[3] One Tavily search. A failure is recorded and the brief continues without it."""
    services = runtime.context
    query = task["query"]
    with services.log.step(f"3 search ({query.group})", query.query) as step:
        try:
            results = services.search.search(query, step)
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return {"errors": [f"Search “{query.query}” failed: {plain_error(error)}"]}
        step.output = preview_urls(results)
    return {"search_results": results}


def preview_urls(results: list[SearchResult]) -> str:
    return f"{len(results)} results: " + ", ".join(r.url for r in results[:6])


def ranking_score(result: SearchResult, official_domain: str) -> float:
    """Tavily's score, raised for the company's own pages and, for its finances, filings."""
    filing = result.group == "financials" and on_host(result.url, PRIMARY_FINANCIAL_HOSTS)
    return result.score + (
        OFFICIAL_BONUS if filing or is_official(result.url, official_domain) else 0
    )


def merged_results(
    state: ResearchState, official_domain: str, profile_urls: set[str]
) -> dict[str, dict]:
    """One entry per URL, with every group and query that found it and its best score."""
    merged: dict[str, dict] = {}
    for result in state.get("search_results", []):
        if result.url in profile_urls:
            continue
        if result.group == "financials" and is_weak_financial_source(result.url):
            continue  # leaves its place to a page with a report behind its figures
        entry = merged.setdefault(
            result.url, {"result": result, "groups": set(), "queries": set(), "score": 0.0}
        )
        entry["groups"].add(result.group)
        entry["queries"].add(result.query)
        entry["score"] = max(entry["score"], ranking_score(result, official_domain))
    return merged


def select_sources(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[4] Merge duplicate URLs, rank them, and keep the best ones.

    Every query gets its best result first, then every group gets at least
    MIN_SOURCES_PER_GROUP, then the remaining places go to the highest scores.
    """
    official_domain = domain_of(state["website"])
    merged = merged_results(state, official_domain, set(state.get("profile_pages", {})))
    ranked = sorted(merged.values(), key=lambda entry: entry["score"], reverse=True)
    chosen: list[dict] = []
    for query in state.get("queries", []):
        best = next((e for e in ranked if query.query in e["queries"] and e not in chosen), None)
        if best:
            chosen.append(best)
    for group in RESEARCH_GROUPS:
        for entry in [e for e in ranked if group in e["groups"]][:MIN_SOURCES_PER_GROUP]:
            if entry not in chosen:
                chosen.append(entry)
    for entry in ranked:
        if len(chosen) >= MAX_WEB_SOURCES:
            break
        if entry not in chosen:
            chosen.append(entry)
    chosen = chosen[:MAX_WEB_SOURCES]

    sources = reused_sources(state["previous"]) if state.get("previous") else []
    sources += [
        Source(
            id=len(sources) + n,
            url=url,
            title="Company website",
            groups=list(RESEARCH_GROUPS),
            official=True,
            content=text,
        )
        for n, (url, text) in enumerate(state.get("profile_pages", {}).items(), start=1)
    ]
    sources += [
        reference.model_copy(update={"id": len(sources) + n})
        for n, reference in enumerate(state.get("reference_sources", []), start=1)
    ]
    for entry in chosen:
        result: SearchResult = entry["result"]
        sources.append(
            Source(
                id=len(sources) + 1,
                url=result.url,
                title=result.title,
                groups=sorted(entry["groups"]),
                published_date=result.published_date,
                official=is_official(result.url, official_domain),
                content=result.snippet,
            )
        )
    with runtime.context.log.step("4 select_sources", f"{len(merged)} unique URLs") as step:
        step.output = "; ".join(f"[{s.id}] {s.url} {s.groups}" for s in sources)
    return {"sources": sources}


def extract_sources(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[5] Fetch full text of the chosen web pages. Failed pages keep their search snippet."""
    services = runtime.context
    sources = [source.model_copy() for source in state["sources"]]
    services.sources.seed(sources)  # agents' new sources are numbered after these
    # Reused sources (update mode) keep their cited passages and aren't read again.
    fresh = [s for s in sources if not s.reused]
    # The company's own pages and its Wikipedia article are already read and routed.
    already_read = set(state.get("profile_pages", {}))
    already_read |= {s.url for s in state.get("reference_sources", [])}
    to_fetch = [s.url for s in fresh if s.url not in already_read]
    with services.log.step("5 extract_sources", to_fetch) as step:
        try:
            texts = services.search.extract(to_fetch, step) if to_fetch else {}
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return {
                "errors": [f"Couldn't read full pages, using search snippets: {plain_error(error)}"]
            }
        for source in fresh:
            if text := readable_text(texts.get(source.url, ""), MAX_PAGE_CHARS):
                source.content = text
            if source.url not in already_read and not state.get("previous"):
                # The company's own pages are already routed by path in step 4, and the
                # Wikipedia article goes to the overview only; an update's pages go only
                # to the analyst whose search found them (fewer tokens).
                source.groups = groups_for(source)
        step.output = (
            f"{sum(1 for url in to_fetch if texts.get(url))}/{len(to_fetch)} pages read; "
            + "; ".join(f"[{s.id}] {s.groups}" for s in sources)
        )
    return {"sources": sources}


def groups_for(source: Source) -> list[ResearchGroup]:
    """The source's own groups, plus every group whose topics its opening mentions. Only
    the opening (what analysts always read): routing on whole pages sent long pages to
    every analyst and raised a Datadog brief's tokens by about a third (RAG, 2026-10-27)."""
    opening = source.content[:MAX_SOURCE_CHARS]
    mentioned = {group for group, words in GROUP_KEYWORDS.items() if words.search(opening)}
    return [
        group
        for group in RESEARCH_GROUPS
        if (group in source.groups or group in mentioned)
        and not (group == "financials" and is_weak_financial_source(source.url))
    ]


def send_analysts(state: ResearchState) -> list[Send]:
    """Start one analyst per group that has sources; they run in parallel."""
    tasks = []
    # Updating: only the fast-changing groups, from the new pages; the rest is reused.
    updating = bool(state.get("previous"))
    for group in UPDATED_GROUPS if updating else RESEARCH_GROUPS:
        group_sources = [s for s in state["sources"] if group in s.groups and not s.reused]
        if updating:
            group_sources = group_sources[:UPDATE_SOURCES_PER_GROUP]
        if group_sources:
            tasks.append(
                Send(
                    "analyst",
                    {
                        "group": group,
                        "company": state["company"],
                        "website": state["website"],
                        "sources": group_sources,
                        "tool_calls": UPDATE_TOOL_CALLS if updating else MAX_ANALYST_TOOL_CALLS,
                    },
                )
            )
    return tasks or [Send("write_brief", state)]


class AnalystTask(TypedDict):
    group: ResearchGroup
    company: str
    website: str
    sources: list[Source]
    tool_calls: int  # searches and page reads allowed: fewer in an update


def format_sources(sources: list[Source], about: str | list[str] | None = None) -> str:
    """Numbered sources for a model to read. With `about`, each long source shows only
    its first chunk and its chunks that best match `about`, within MAX_SOURCE_CHARS."""
    blocks = []
    for source in sources:
        header = f"[{source.id}] {source.title} ({source.url})"
        if source.published_date:
            header += f" published {source.published_date}"
        content = source.content if about is None else focus(source.content, about)
        blocks.append(f"{header}\n{content}")
    return "\n\n---\n\n".join(blocks)


def all_sources(state: ResearchState) -> list[Source]:
    """Selected sources plus those the analysts found, one per id."""
    by_id = {source.id: source for source in state.get("sources", [])}
    by_id |= {source.id: source for source in state.get("extra_sources", [])}
    return sorted(by_id.values(), key=lambda source: source.id)


def run_expert[T: BaseModel](
    services: Services,
    step: StepRecord,
    system: str,
    user: str,
    tools: list[AgentTool],
    finish: type[T],
    max_tool_calls: int,
) -> T:
    """Run a ReAct expert; if its loop fails, fall back to one structured call. Raises
    only if the fallback fails too."""
    try:
        return services.llm.run_agent(system, user, tools, finish, step, max_tool_calls)
    except Exception as error:
        step.stop_reason = f"agent failed ({type(error).__name__}), used one-shot fallback"
        step.trace.append(
            {"turn": len(step.trace) + 1, "action": "fallback", "observation": preview(str(error))}
        )
        return services.llm.structured(finish, system, user, step)


def analyst(task: AnalystTask, runtime: Runtime[Services]) -> dict:
    """[6] Analyst expert (ReAct): turn one group's sources into structured, cited facts.

    It may search the web and read pages to fill gaps, within MAX_ANALYST_TOOL_CALLS
    and the analysts' shared credit pool. If the loop fails, a one-shot call runs instead.
    """
    services = runtime.context
    group = task["group"]
    touched: list[Source] = []
    with services.log.step(f"6 analyst ({group})", [s.id for s in task["sources"]]) as step:
        if services.budget.time_left() < MIN_SECONDS_FOR_LLM:
            step.error = "skipped: time limit"
            return {
                "errors": [
                    f"Skipped the {SECTION_NAMES[group]} section to stay within the time limit."
                ]
            }
        tool_calls = task.get("tool_calls", MAX_ANALYST_TOOL_CALLS)
        system = analyst_system(group, date.today().isoformat(), tool_calls)
        user = (
            f"Company: {task['company']} ({task['website']})\n\nSources:\n\n"
            f"{format_sources(task['sources'], reading_questions(group))}"
        )
        pools = ("people", "analysts") if group == "people" else ("analysts",)
        tools = web_tools(services, pools, group=group, touched=touched)
        try:
            findings = run_expert(services, step, system, user, tools, AnalystFindings, tool_calls)
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return {
                "errors": [
                    f"Couldn't research the {SECTION_NAMES[group]} section: {plain_error(error)}"
                ]
            }
        valid_ids = {s.id for s in task["sources"]} | {s.id for s in touched}
        for fact in findings.facts:
            fact.source_ids = [i for i in fact.source_ids if i in valid_ids]
        findings.facts = [fact for fact in findings.facts if fact.source_ids]
        step.output = findings.model_dump_json()
    return {"findings": [findings], "extra_sources": touched}


WRITER_FAILED_PREFIX = "Couldn't write the brief"
NO_SOURCES = (
    "We couldn't reach the web search, so there was nothing to research. "
    "Check your internet connection and try again."
)
NOTHING_WRITTEN = (
    "The AI couldn't write this brief (it may be busy or over its free limit). "
    "Please try again in a few minutes: the searches are saved for 24 hours, so trying "
    "again uses no more search credits."
)


def empty_brief() -> Brief:
    return Brief(tldr=[], financials=[], developments=[], deals=[], people=[])


def brief_problem(state: ResearchState) -> str | None:
    """Why a finished run has no usable brief, in plain words; None if it is fine.
    Instead of an empty brief full of "not found", users get this message."""
    if not all_sources(state):
        return NO_SOURCES
    findings = state.get("findings", [])
    writer_failed = any(e.startswith(WRITER_FAILED_PREFIX) for e in state.get("errors", []))
    if writer_failed or not any(f.facts for f in findings):
        return NOTHING_WRITTEN
    return None


def write_brief(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[7] Writer expert: turn all facts into the brief's five sections."""
    services = runtime.context
    findings = state.get("findings", [])
    payload = {
        "facts": [fact.model_dump() for f in findings for fact in f.facts],
        "conflicts": [c for f in findings for c in f.conflicts],
        "unavailable": [u for f in findings for u in f.unavailable],
    }
    with services.log.step("7 write_brief", f"{len(payload['facts'])} facts") as step:
        if not payload["facts"]:
            # Nothing to write from: skip the AI call; brief_problem explains it.
            step.output = "skipped: no facts"
            return {"brief": empty_brief()}
        system = WRITER_SYSTEM.format(today=date.today().isoformat())
        user = (
            f"Company: {state['company']} ({state['website']})\n\n{json.dumps(payload, indent=1)}"
        )
        try:
            brief = services.llm.structured(Brief, system, user, step)
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return {
                "brief": empty_brief(),
                "errors": [f"{WRITER_FAILED_PREFIX}: {plain_error(error)}"],
            }
        step.output = brief.model_dump_json()
    return {"brief": brief}


def check(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[8] Code checks: drop uncited claims and financial numbers not found in facts."""
    findings = state.get("findings", [])
    facts = [fact for f in findings for fact in f.facts]
    sources = all_sources(state)
    with runtime.context.log.step("8 check_brief", f"{len(facts)} facts") as step:
        brief, removed = check_brief(state["brief"], facts, sources)
        brief = lead_with_newest_revenue(
            brief, facts_with_strong_sources(facts, sources), state["company"]
        )
        step.output = (
            f"removed {len(removed)}: {removed}; "
            f"headline figures found but not shown: {missing_headlines(facts, brief)}"
        )
    return {"brief": brief, "removed_claims": removed}


def fact_check(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[9] Fact-checker: one model call judges whether each claim's cited sources say it.
    Unsupported and contradicted claims are removed; partly supported ones are labeled.
    If the call fails, the brief is kept and the problem is noted."""
    services = runtime.context
    brief = state["brief"].model_copy(deep=True)
    claims = claims_to_check(brief)
    if state.get("previous"):
        # An update checks only claims citing a new source. The rest rest on the last
        # brief's sources, already checked against their whole pages; the short passages
        # kept since often lack a leader's title, so checking again removed 5 true leaders
        # from a Datadog update (2026-10-28).
        reused = {source.id for source in all_sources(state) if source.reused}
        claims = [
            (section, bullet) for section, bullet in claims if set(bullet.source_ids) - reused
        ]
    with services.log.step("9 fact_check", f"{len(claims)} claims") as step:
        if not claims:
            step.output = "skipped: no claims"
            return {}
        sources = {source.id: source for source in all_sources(state)}
        about = brief.tldr[0].text if brief.tldr else ""

        def ask_checker(to_check: list[tuple[str, Bullet]]) -> ClaimChecks:
            user = (
                f"The brief is about {state['company']} ({state['website']}): {about}\n\n"
                f"{evidence_text(to_check, sources)}"
            )
            return services.llm.structured(ClaimChecks, FACT_CHECK_SYSTEM, user, step)

        try:
            answer = ask_checker(claims)
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return {"errors": [f"The fact check couldn't run: {plain_error(error)}"]}
        checks = answer.checks
        if rechecked := marked_for_removal(checks):
            try:
                second = ask_checker([claims[i] for i in rechecked]).checks
            except Exception as error:
                # The first look stands: it is a full check, just without its second opinion.
                step.error = f"second look: {type(error).__name__}: {error}"
                second = []
            checks = after_second_look(checks, rechecked, second)
        brief, removed = apply_checks(brief, claims, checks)
        # A removed figure may be one the "What this means" line relied on.
        brief, note = check_financial_summary(brief)
        removed += [note] if note else []
        step.output = ClaimChecks(checks=checks).model_dump_json()
    update = {"brief": brief, "removed_claims": state.get("removed_claims", []) + removed}
    if skipped := unchecked_count(claims, checks):
        update["errors"] = [
            f"The fact check gave no verdict on {skipped} of {len(claims)} claims, so they are "
            "marked as partly confirmed."
        ]
    return update


def is_research_step(step_name: str) -> bool:
    """A step of the brief's own ("9 fact_check"), not of the prep sheet cut from it ("P2
    talking_points"), which names its own backup models (prep/pack.py)."""
    return step_name[:1].isdigit()


def finalize(state: ResearchState, runtime: Runtime[Services]) -> dict:
    """[10] Render the brief with its source list and freshness warnings."""
    with runtime.context.log.step("10 finalize", "") as step:
        cite = Citer()
        backup_note = runtime.context.llm.backup_note(is_research_step)
        # After the fact check, so it doesn't judge the words "may be outdated".
        brief = review_ceos(state["brief"], state["company"], all_sources(state))
        markdown = render_markdown(
            state["company"],
            state["website"],
            with_standard_amounts(brief),
            all_sources(state),
            state.get("removed_claims", []),
            state.get("errors", []),
            cite=cite,
            model_notes=[backup_note] if backup_note else [],
        )
        # The brief shows display numbers; this records which source each one is.
        numbers = {number: source_id for source_id, number in cite.numbers.items()}
        step.output = f"{len(markdown)} characters; display number -> source id: {numbers}"
    return {"brief": brief, "markdown": markdown, "display_numbers": cite.numbers}


# ----- Graph -----


def build_research_graph():
    graph = StateGraph(ResearchState, context_schema=Services)
    graph.add_node("fetch_profile", fetch_profile)
    graph.add_node("plan_queries", plan_queries)
    # Task nodes take (task, runtime), which LangGraph supports but its type hints don't
    # describe, so the type checker is told to skip these lines.
    graph.add_node("search", search)  # pyright: ignore[reportArgumentType]
    graph.add_node("select_sources", select_sources)
    graph.add_node("extract_sources", extract_sources)
    graph.add_node("analyst", analyst)  # pyright: ignore[reportArgumentType]
    graph.add_node("write_brief", write_brief)
    graph.add_node("check_brief", check)
    graph.add_node("fact_check", fact_check)
    graph.add_node("finalize", finalize)

    graph.add_edge(START, "fetch_profile")
    graph.add_edge("fetch_profile", "plan_queries")
    graph.add_conditional_edges("plan_queries", send_searches, ["search"])
    graph.add_edge("search", "select_sources")
    graph.add_edge("select_sources", "extract_sources")
    graph.add_conditional_edges("extract_sources", send_analysts, ["analyst", "write_brief"])
    graph.add_edge("analyst", "write_brief")
    graph.add_edge("write_brief", "check_brief")
    graph.add_edge("check_brief", "fact_check")
    graph.add_edge("fact_check", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


def research_input(company: str, website: str) -> ResearchState:
    """The graph's starting state, from validated inputs (raises InvalidInput)."""
    return {"company": clean_company_name(company), "website": clean_website(website)}


def check_website_belongs(start: ResearchState, services: Services) -> None:
    """Before any credits are spent, open the website and make sure it mentions the
    company. Raises WrongWebsite if the page opens and the name isn't on it.

    Regression: after one brief, a new name was researched with the previous
    company's website, giving correct-looking facts about the wrong company. Sites that
    block visits or don't open are let through, since they can't be checked."""
    company, website = start["company"], start["website"]
    if services.check_site(website, company).status == "name_not_on_page":
        raise WrongWebsite(
            f"{domain_of(website)} doesn't mention “{company}”, so it may be another "
            "company's website. Check the website, or clear it and we'll find it."
        )


def run_research(company: str, website: str, services: Services) -> ResearchState:
    """Validate inputs, check the website belongs to the company, run the graph, and
    return the final state."""
    start = research_input(company, website)
    check_website_belongs(start, services)
    return cast(ResearchState, build_research_graph().invoke(start, context=services))


def save_research_run(state: ResearchState, services: Services) -> Path:
    """Save the run log, brief, and sources to runs/; returns the log path."""
    sources = [source.model_dump() for source in all_sources(state)]
    files = {"brief.md": state["markdown"], "sources.json": json.dumps(sources, indent=2)}
    return services.log.save(services.budget, files)
