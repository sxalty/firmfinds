"""The discovery graph: criteria in, a short list of matching companies out.

    plan queries → search × 3 (parallel) → read list pages → Discovery Expert (LLM)
    → shortlist (code) → classify (LLM) → find websites (LLM) → check sites (code)

The Discovery Expert only extracts: it lists every company the sources name and what
they state about each. Code does the judging, because a model asked to both find and
judge returned empty or tiny lists (see PLAN.md, Problems).

It reuses the research graph's search node. The user picks a company from the list
to research; see docs/DESIGN.md.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel

from company_brief.models import (
    Candidate,
    CompanyKinds,
    DiscoveryCriteria,
    DiscoveryFindings,
    DiscoveryState,
    Homepages,
    Match,
    SearchQuery,
    SizeFit,
    Source,
)
from company_brief.pages import readable_text
from company_brief.prompts import CLASSIFY_SYSTEM, DISCOVERY_SYSTEM, WEBSITES_SYSTEM
from company_brief.research import InvalidInput, format_sources, search, send_searches
from company_brief.services import Services, StepRecord
from company_brief.urls import domain_of
from company_brief.websites import homepage, normalized

MAX_LIST_PAGES = 4  # up to 5 pages cost 1 credit to read
MAX_SOURCES = 15
MAX_LIST_PAGE_CHARS = 8000
MAX_MATCHES = 8
# Website visits per search; the rest of a long list is not shown anyway.
MAX_SITE_CHECKS = 12
# Companies passed on to the classify and website steps.
MAX_SHORTLIST = 16
MAX_FIELD_CHARS = 80
# How each website check is shown, best first; the order is also the ranking.
SITE_LABELS = {
    "confirmed": "✓ site checked",
    "blocked": "⚠ site blocked automatic checks",
    "unreachable": "⚠ site didn't open",
    "redirected": "⚠ now redirects to {domain}, may have been acquired",
    "name_not_on_page": "website not confirmed",
    "missing": "website not found",
}
# A website is shown only when it is (probably) the company's own.
SHOW_WEBSITE = ("confirmed", "blocked", "unreachable", "redirected")
SIZE_LABELS = {"in_range": "in your range", "outside_range": "⚠ outside your range"}
UNCLEAR_NOTE = " (⚠ may be a services firm)"
SITE_RANK = {status: rank for rank, status in enumerate(SITE_LABELS)}
SIZE_RANK = {"in_range": 0, "unknown": 1, "outside_range": 2}
KIND_RANK = {"product": 0, "unknown": 1, "unclear": 2}


# ----- Input validation -----


def employee_range(size: str) -> tuple[int, int] | None:
    """'100-200', '100 to 200', or '100–200 employees' -> (100, 200)."""
    numbers = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", size)]
    if len(numbers) == 1:
        return numbers[0], numbers[0]
    if len(numbers) == 2 and numbers[0] <= numbers[1]:
        return numbers[0], numbers[1]
    return None


# The size brackets LinkedIn, Crunchbase, and most company lists use.
SIZE_BRACKETS = ((1, 10), (11, 50), (51, 200), (201, 500), (501, 1000), (1001, 5000), (5001, 10000))


def size_bracket(criteria: DiscoveryCriteria) -> str | None:
    """The standard bracket that overlaps the range most: 100-200 -> '51-200'."""
    if criteria.min_employees is None:
        return None

    def overlap(bracket: tuple[int, int]) -> int:
        return min(bracket[1], criteria.max_employees) - max(bracket[0], criteria.min_employees)

    low, high = max(SIZE_BRACKETS, key=overlap)
    return f"{low}-{high}"


def clean_criteria(industry: str, location: str, size: str | None = None) -> DiscoveryCriteria:
    fields = {"industry": " ".join(industry.split()), "location": " ".join(location.split())}
    for label, value in fields.items():
        if not value:
            raise InvalidInput(f"Enter an {label}." if label == "industry" else "Enter a location.")
        if len(value) > MAX_FIELD_CHARS:
            raise InvalidInput(f"Keep the {label} under {MAX_FIELD_CHARS} characters.")
    size = " ".join((size or "").split()) or None
    bounds = None
    if size and not (bounds := employee_range(size)):
        raise InvalidInput(f"“{size}” isn't a size like 100-200.")
    return DiscoveryCriteria(
        **fields,
        size=size,
        min_employees=bounds[0] if bounds else None,
        max_employees=bounds[1] if bounds else None,
    )


def describe_criteria(criteria: DiscoveryCriteria) -> str:
    parts = [criteria.industry, criteria.location]
    if criteria.size:
        parts.append(f"{criteria.size} employees")
    return " · ".join(parts)


# ----- Nodes -----


def plan_discovery_queries(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D1] Three searches from templates: plain, by size bracket, and 'top startups'.

    Sizes are searched with the standard bracket ("51-200 employees") because that is
    how company lists state them, rather than the user's exact range."""
    c = state["criteria"]
    bracket = size_bracket(c)
    sized = f'{c.industry} companies {c.location} "{bracket} employees"' if bracket else None
    texts = [
        f"{c.industry} companies headquartered in {c.location}",
        sized or f"list of {c.industry} companies in {c.location}",
        f"top {c.industry} startups {c.location}",
    ]
    queries = [SearchQuery(group="overview", query=text) for text in texts]
    with runtime.context.log.step("D1 plan_queries", describe_criteria(c)) as step:
        step.output = "; ".join(texts)
    return {"queries": queries}


def read_list_pages(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D3] Number the search results as sources and read the top pages in full, keeping
    their links to company websites."""
    services = runtime.context
    unique = {}
    for result in sorted(state.get("search_results", []), key=lambda r: r.score, reverse=True):
        unique.setdefault(result.url, result)
    results = list(unique.values())[:MAX_SOURCES]
    sources = [
        Source(
            id=n,
            url=r.url,
            title=r.title,
            groups=["overview"],
            content=r.snippet,
            published_date=r.published_date,
        )
        for n, r in enumerate(results, start=1)
    ]
    to_read = [s.url for s in sources[:MAX_LIST_PAGES]]
    with services.log.step("D3 read_list_pages", to_read) as step:
        try:
            pages = services.search.extract(to_read, step) if to_read else {}
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return {"sources": sources, "errors": [f"Couldn't read list pages: {error}"]}
        for source in sources:
            text = readable_text(pages.get(source.url, ""), MAX_LIST_PAGE_CHARS, source.url)
            if text:
                source.content = text
        step.output = f"{sum(1 for url in to_read if pages.get(url))}/{len(to_read)} pages read"
    return {"sources": sources}


def discovery_expert(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D4] Discovery Expert: pick matching companies from the sources, with evidence."""
    services = runtime.context
    criteria = state["criteria"]
    sources = state.get("sources", [])
    with services.log.step("D4 discovery_expert", f"{len(sources)} sources") as step:
        if not sources:
            step.error = "no sources"
            return {"candidates": [], "errors": ["No search results to choose from."]}
        # The size range is left out on purpose: shown it, the model filtered by it even
        # when told not to. Code compares sizes in check_candidates.
        context = f"Industry: {criteria.industry} · Location: {criteria.location}"
        user = f"{context}\n\nSources:\n\n{format_sources(sources)}"
        try:
            findings = services.llm.structured(DiscoveryFindings, DISCOVERY_SYSTEM, user, step)
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"
            return {"candidates": [], "errors": [f"The Discovery Expert failed: {error}"]}
        step.output = findings.model_dump_json()
    return {"candidates": findings.candidates}


def size_fit(candidate: Candidate, criteria: DiscoveryCriteria) -> SizeFit:
    if criteria.min_employees is None or not candidate.employees:
        return "unknown"
    stated = employee_range(candidate.employees)
    if stated is None:
        return "unknown"
    low, high = stated
    overlaps = low <= criteria.max_employees and high >= criteria.min_employees
    return "in_range" if overlaps else "outside_range"


# Firms that serve an industry rather than being in it ("SaaS consultants"). Filtered in
# code: asking the model to exclude them made it return no companies at all.
SERVICE_FIRM_WORDS = ("consult", "agency", "staffing", "outsourc", "implementation partner")


def is_service_firm(candidate: Candidate, criteria: DiscoveryCriteria) -> bool:
    described = f"{candidate.name} {candidate.does or ''}".lower()
    wanted = criteria.industry.lower()
    return any(word in described and word not in wanted for word in SERVICE_FIRM_WORDS)


def sources_by_id(state: DiscoveryState) -> dict[int, Source]:
    return {source.id: source for source in state.get("sources", [])}


def evidence_reason(candidate: Candidate, sources: dict[int, Source]) -> str:
    """Why it's on the list, in the sources' own words: the lists that name it."""
    return "Named in: " + "; ".join(f"{sources[i].title} [{i}]" for i in candidate.source_ids)


def shortlist(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D5] Code: drop duplicates, uncited companies, and obvious service firms, then rank
    by the evidence (size in range, stated location, website, number of sources)."""
    services = runtime.context
    criteria = state["criteria"]
    sources = sources_by_id(state)
    with services.log.step("D5 shortlist", f"{len(state['candidates'])} candidates") as step:
        unique: list[Candidate] = []
        skipped: list[str] = []
        seen: set[str] = set()
        for candidate in state["candidates"]:
            candidate = candidate.model_copy()
            candidate.source_ids = sorted({i for i in candidate.source_ids if i in sources})
            candidate.website = homepage(candidate.website) if candidate.website else None
            keys = {normalized(candidate.name)} - {""}
            if candidate.website:
                keys.add(domain_of(candidate.website))
            if not candidate.source_ids or not keys or keys & seen:
                continue
            if is_service_firm(candidate, criteria):
                skipped.append(candidate.name)
                continue
            seen |= keys
            unique.append(candidate)
        unique.sort(
            key=lambda c: (
                SIZE_RANK[size_fit(c, criteria)],
                c.location is None,
                c.website is None,
                -len(c.source_ids),
            )
        )
        kept = unique[:MAX_SHORTLIST]
        step.output = f"kept {[c.name for c in kept]} | skipped as service firms: {skipped}"
    return {"shortlist": kept}


def company_list(candidates: list[Candidate], sources: dict[int, Source]) -> str:
    """The companies as one line each, for the classify and website questions."""
    return "\n".join(
        f"- {c.name} | does: {c.does or 'not stated'} | location: {c.location or 'not stated'}"
        f" | named in: {'; '.join(sources[i].title for i in c.source_ids)}"
        for c in candidates
    )


def ask_about[T: BaseModel](
    services: Services, step: StepRecord, schema: type[T], system: str, user: str
) -> dict[str, Any]:
    """Ask one question about a list of companies; answers keyed by normalized name.
    A failed call is logged and returns no answers, so the companies carry on unjudged."""
    try:
        answer = services.llm.structured(schema, system, user, step)
    except Exception as error:
        step.error = f"{type(error).__name__}: {error}"
        return {}
    step.output = answer.model_dump_json()
    return {normalized(item.name): item for item in answer.companies}


def classify(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D6] One model call: is each company a software product company or a services
    firm, and what does it sell? Services firms are dropped."""
    services = runtime.context
    candidates = state.get("shortlist", [])
    with services.log.step("D6 classify", [c.name for c in candidates]) as step:
        if not candidates:
            return {"kinds": {}}
        user = (
            f"Industry: {state['criteria'].industry}\n\n"
            f"{company_list(candidates, sources_by_id(state))}"
        )
        kinds = ask_about(services, step, CompanyKinds, CLASSIFY_SYSTEM, user)
    kept = [
        c
        for c in candidates
        if (kind := kinds.get(normalized(c.name))) is None or kind.kind != "services"
    ]
    return {"kinds": kinds, "shortlist": kept}


def find_websites(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D7] One model call: suggest homepages for top companies that have none. Every
    suggestion is visited in the next step, so only real, matching sites get a check."""
    services = runtime.context
    candidates = [c.model_copy() for c in state.get("shortlist", [])]
    missing = [c for c in candidates[:MAX_SITE_CHECKS] if not c.website]
    with services.log.step("D7 find_websites", [c.name for c in missing]) as step:
        if missing:
            user = company_list(missing, sources_by_id(state))
            pages = ask_about(services, step, Homepages, WEBSITES_SYSTEM, user)
            for c in missing:
                if (page := pages.get(normalized(c.name))) and page.website:
                    c.website = homepage(page.website)
    return {"shortlist": candidates}


def check_sites(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D8] Code: visit the top websites, then rank by size fit, product company, and
    website result, and keep the best 8."""
    services = runtime.context
    criteria = state["criteria"]
    sources = sources_by_id(state)
    kinds = state.get("kinds", {})
    to_check = state.get("shortlist", [])[:MAX_SITE_CHECKS]
    with services.log.step("D8 check_sites", [c.website for c in to_check]) as step:
        with ThreadPoolExecutor(max_workers=MAX_MATCHES) as pool:
            results = list(pool.map(lambda c: services.check_site(c.website, c.name), to_check))
        matches = []
        for candidate, site in zip(to_check, results, strict=True):
            kind = kinds.get(normalized(candidate.name))
            matches.append(
                Match(
                    candidate=candidate,
                    site=site,
                    size_fit=size_fit(candidate, criteria),
                    kind=kind.kind if kind else "unknown",
                    summary=kind.summary if kind else None,
                    reason=evidence_reason(candidate, sources),
                )
            )
        matches.sort(
            key=lambda m: (SIZE_RANK[m.size_fit], KIND_RANK[m.kind], SITE_RANK[m.site.status])
        )
        step.output = "; ".join(
            f"{m.candidate.name}: {m.site.status}, {m.size_fit}, {m.kind}" for m in matches
        )
    return {"matches": matches[:MAX_MATCHES]}


def render_match(n: int, match: Match) -> list[str]:
    c = match.candidate
    status = match.site.status
    label = SITE_LABELS[status].format(domain=match.site.redirected_to)
    website = f"{c.website} " if c.website and status in SHOW_WEBSITE else ""
    if c.does:
        does = f"What it does: {c.does}"
    elif match.summary:
        does = f"What it does (AI summary, not from a source): {match.summary}"
    else:
        does = "What it does: not found"
    if match.kind == "unclear":
        does += UNCLEAR_NOTE
    size = c.employees or "not found"
    if match.size_fit in SIZE_LABELS:
        size += f" ({SIZE_LABELS[match.size_fit]})"
    lines = [
        f"{n}. **{c.name}** — {website}({label})",
        f"   - {does}",
        f"   - {match.reason}",
        f"   - Based in: {c.location or 'not found'} · Employees: {size}",
    ]
    if status == "confirmed":
        lines.append(
            f'   - Research it: `uv run python -m company_brief research "{c.name}" '
            f"{domain_of(c.website)}`"
        )
    return lines + [""]


def render_discovery(state: DiscoveryState) -> str:
    matches = state.get("matches", [])
    lines = [f"# Discovery: {describe_criteria(state['criteria'])}", ""]
    if matches:
        lines.append(
            f"{len(matches)} companies. Locations and sizes come only from the sources; "
            '"not found" means no source stated it.'
        )
    else:
        lines.append(
            "No matching companies found in the sources. Try a broader industry or a larger area."
        )
    lines.append("")
    for n, match in enumerate(matches, start=1):
        lines += render_match(n, match)
    if errors := state.get("errors"):
        lines += ["## Problems", ""] + [f"- {e}" for e in errors] + [""]
    cited = {i for m in matches for i in m.candidate.source_ids}
    lines += ["## Sources", ""]
    lines += [f"[{s.id}] {s.title} — {s.url}  " for s in state.get("sources", []) if s.id in cited]
    return "\n".join(lines).rstrip() + "\n"


def finalize_discovery(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    with runtime.context.log.step("D9 finalize", "") as step:
        markdown = render_discovery(state)
        step.output = f"{len(markdown)} characters"
    return {"markdown": markdown}


# ----- Graph -----


def build_discovery_graph():
    graph = StateGraph(DiscoveryState, context_schema=Services)
    graph.add_node("plan_queries", plan_discovery_queries)
    graph.add_node("search", search)
    graph.add_node("read_list_pages", read_list_pages)
    graph.add_node("discovery_expert", discovery_expert)
    graph.add_node("shortlist", shortlist)
    graph.add_node("classify", classify)
    graph.add_node("find_websites", find_websites)
    graph.add_node("check_sites", check_sites)
    graph.add_node("finalize", finalize_discovery)

    graph.add_edge(START, "plan_queries")
    graph.add_conditional_edges("plan_queries", send_searches, ["search"])
    graph.add_edge("search", "read_list_pages")
    graph.add_edge("read_list_pages", "discovery_expert")
    graph.add_edge("discovery_expert", "shortlist")
    graph.add_edge("shortlist", "classify")
    graph.add_edge("classify", "find_websites")
    graph.add_edge("find_websites", "check_sites")
    graph.add_edge("check_sites", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


def run_discovery(criteria: DiscoveryCriteria, services: Services) -> DiscoveryState:
    return build_discovery_graph().invoke({"criteria": criteria}, context=services)
