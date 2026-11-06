"""The discovery graph: criteria in, a short list of matching companies out.

    plan queries → search × 3 (parallel) → read list pages → Discovery Expert (LLM)
    → shortlist (code) → classify (LLM) → estimate location and size (LLM)
    → find websites (LLM) → check sites (code)

The Discovery Expert only extracts: it lists every company the sources name and what
they state about each. Code does the judging, because a model asked to both find and
judge returned empty or tiny lists (see PLAN.md, Problems).

It reuses the research graph's search node. The user picks a company from the list
to research; see docs/DESIGN.md.
"""

import math
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel

from firmfinds.ai.language_model import plain_error
from firmfinds.core.models import (
    Area,
    Candidate,
    CompanyEstimate,
    CompanyEstimates,
    CompanyKinds,
    DiscoveryCriteria,
    DiscoveryFindings,
    DiscoveryState,
    Homepages,
    KindCheck,
    Match,
    SearchQuery,
    SizeFit,
    Source,
)
from firmfinds.core.pages import readable_text
from firmfinds.core.run_log import StepRecord
from firmfinds.core.urls import domain_of
from firmfinds.discovery.websites import homepage, name_in_address, normalized
from firmfinds.research.graph import InvalidInput, format_sources, search, send_searches
from firmfinds.research.prompts import (
    CLASSIFY_SYSTEM,
    DISCOVERY_SYSTEM,
    ESTIMATE_SYSTEM,
    WEBSITES_SYSTEM,
)
from firmfinds.research.render import Citer
from firmfinds.services import Services

MAX_LIST_PAGES = 4  # up to 5 pages cost 1 credit to read
MAX_SOURCES = 15
MAX_LIST_PAGE_CHARS = 8000
MAX_MATCHES = 12
# Website visits per search; the rest of a long list is not shown anyway.
MAX_SITE_CHECKS = 12
# Companies passed on to the classify and website steps.
MAX_SHORTLIST = 16
MAX_FIELD_CHARS = 80
# How each website check is shown.
SITE_LABELS = {
    "confirmed": "✓ site checked",
    "blocked": "⚠ site blocked automatic checks",
    "unreachable": "⚠ site didn't open",
    "redirected": "⚠ now redirects to {domain}, may have been acquired",
    "name_not_on_page": "website not confirmed",
    "name_not_in_address": "website not confirmed",
    "missing": "website not found",
}
# A website is shown only when it is (probably) the company's own.
SHOW_WEBSITE = ("confirmed", "blocked", "unreachable", "redirected")
SIZE_LABELS = {"in_range": "in your range", "outside_range": "⚠ outside your range"}
UNCLEAR_NOTE = " (⚠ may be a services firm)"
SIZE_RANK = {"in_range": 0, "unknown": 1, "outside_range": 2}
KIND_RANK = {"product": 0, "unknown": 1, "unclear": 2}
AREA_RANK = {"in_area": 0, None: 1, "unclear": 1, "same_country": 2, "other_country": 3}
AREA_LABELS: dict[Area | None, str] = {
    "same_country": "⚠ outside your area",
    "other_country": "⚠ in another country",
}


# ----- Input validation -----


# No upper limit, for sizes like "500+" (read as 500-500 before, so a 2,000-person company
# counted as outside the range).
NO_LIMIT = 10**9
MAX_SIZE_DIGITS = 10
OPEN_ABOVE = re.compile(r"\+|\bover\b|\bmore than\b|\bat least\b|\bor more\b", re.IGNORECASE)
OPEN_BELOW = re.compile(r"\bunder\b|\bless than\b|\bup to\b|\bfewer than\b", re.IGNORECASE)


def employee_range(size: str) -> tuple[int, int] | None:
    """'100-200', '100 to 200', or '100–200 employees' -> (100, 200); '500+' or 'over
    500' -> (500, NO_LIMIT); 'under 50' -> (1, 50)."""
    found = [n.replace(",", "") for n in re.findall(r"\d[\d,]*", size)]
    if any(len(n) > MAX_SIZE_DIGITS for n in found):
        return None  # int() refuses thousands of digits (sweep, 2026-11-06: a server error)
    numbers = [int(n) for n in found]
    if not numbers or min(numbers) < 1:
        return None  # a company has at least 1 person ("0" or "under 0" isn't a size)
    if len(numbers) == 1:
        if OPEN_ABOVE.search(size):
            return numbers[0], NO_LIMIT
        if OPEN_BELOW.search(size):
            return 1, numbers[0]
        return numbers[0], numbers[0]
    if len(numbers) == 2 and numbers[0] <= numbers[1]:
        return numbers[0], numbers[1]
    return None


# The size brackets LinkedIn, Crunchbase, and most company lists use.
SIZE_BRACKETS = ((1, 10), (11, 50), (51, 200), (201, 500), (501, 1000), (1001, 5000), (5001, 10000))


def size_bracket(criteria: DiscoveryCriteria) -> str | None:
    """The standard bracket that overlaps the range most: 100-200 -> '51-200'. With no
    upper limit, the bracket just above the minimum: 500+ -> '501-1000'."""
    if criteria.min_employees is None or criteria.max_employees is None:
        return None
    if criteria.max_employees == NO_LIMIT:
        low, high = next(
            (b for b in SIZE_BRACKETS if b[1] > criteria.min_employees), SIZE_BRACKETS[-1]
        )
        return f"{low}-{high}"

    smallest, largest = criteria.min_employees, criteria.max_employees

    def overlap(bracket: tuple[int, int]) -> int:
        return min(bracket[1], largest) - max(bracket[0], smallest)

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
            return {
                "sources": sources,
                "errors": [f"Couldn't read list pages: {plain_error(error)}"],
            }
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
            return {
                "candidates": [],
                "errors": [f"The Discovery Expert failed: {plain_error(error)}"],
            }
        step.output = findings.model_dump_json()
    return {"candidates": findings.candidates}


def size_fit(candidate: Candidate, criteria: DiscoveryCriteria) -> SizeFit:
    """Compare the stated size (or, failing that, the AI's estimate) with the range."""
    employees = candidate.employees or candidate.employees_estimate
    if criteria.min_employees is None or criteria.max_employees is None or not employees:
        return "unknown"
    stated = employee_range(employees)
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
) -> T | None:
    """Ask one question about a list of companies. A failed call is logged and returns
    None, so the companies carry on unjudged."""
    try:
        answer = services.llm.structured(schema, system, user, step)
    except Exception as error:
        step.error = f"{type(error).__name__}: {error}"
        return None
    step.output = answer.model_dump_json()
    return answer


def by_name(answer: CompanyKinds | CompanyEstimates | Homepages | None) -> dict[str, Any]:
    """An answer's per-company items, keyed by normalized company name."""
    return {normalized(item.name): item for item in answer.companies} if answer else {}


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
        kinds = by_name(ask_about(services, step, CompanyKinds, CLASSIFY_SYSTEM, user))
    kept = [
        c
        for c in candidates
        if (kind := kinds.get(normalized(c.name))) is None or kind.kind != "services"
    ]
    return {"kinds": kinds, "shortlist": kept}


def rank(candidate: Candidate, criteria: DiscoveryCriteria, kinds: dict) -> tuple:
    """Best first: in the area, then size fit, then a product company."""
    kind = kinds.get(normalized(candidate.name))
    return (
        AREA_RANK[candidate.area],
        SIZE_RANK[size_fit(candidate, criteria)],
        KIND_RANK[kind.kind if kind else "unknown"],
    )


COUNTRY_NAMES = {
    "usa": "united states",
    "us": "united states",
    "u s": "united states",
    "united states of america": "united states",
    "uk": "united kingdom",
}


def same_country(first: str | None, second: str | None) -> bool | None:
    """Compare country names in code ('USA' == 'United States'); None if either is unknown."""
    if not first or not second:
        return None
    first, second = (COUNTRY_NAMES.get(normalized(c), normalized(c)) for c in (first, second))
    return first == second


EARTH_RADIUS_MILES = 3958.8


def miles_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance (haversine). The model gives coordinates; code does the math."""
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(h))


def distance_from_area(found: CompanyEstimate, answer: CompanyEstimates) -> float | None:
    lat1, lon1 = found.latitude, found.longitude
    lat2, lon2 = answer.area_latitude, answer.area_longitude
    if lat1 is None or lon1 is None or lat2 is None or lon2 is None:
        return None
    return miles_between(lat1, lon1, lat2, lon2)


def compare_area(found: CompanyEstimate, area_country: str | None) -> Area:
    """The model says only whether a company is in the area and which country it is in;
    code decides same vs other country (the model called New Jersey another country when
    the area was 'Urbana-Champaign')."""
    if found.in_area == "yes":
        return "in_area"
    if found.in_area == "unclear":
        return "unclear"
    match same_country(found.country, area_country):
        case True:
            return "same_country"
        case False:
            return "other_country"
    return "same_country"  # based elsewhere, country unknown: don't call it foreign


def estimate(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D7] One model call: where each company is based, roughly how big it is, and
    whether it is in the requested area. Sources usually don't say (articles mention
    companies without describing them), and without this the ranking was blind: giants
    that only partner locally rose to the top. Estimates are labeled wherever shown."""
    services = runtime.context
    criteria = state["criteria"]
    candidates = [c.model_copy() for c in state.get("shortlist", [])]
    with services.log.step("D7 estimate", [c.name for c in candidates]) as step:
        if candidates:
            user = (
                f"Requested area: {criteria.location}\n\n"
                f"{company_list(candidates, sources_by_id(state))}"
            )
            answer = ask_about(services, step, CompanyEstimates, ESTIMATE_SYSTEM, user)
            estimates = by_name(answer)
            area_country = answer.area_country if answer else None
            for c in candidates:
                if found := estimates.get(normalized(c.name)):
                    c.location_estimate = found.headquarters
                    c.employees_estimate = found.employees
                    c.area = compare_area(found, area_country)
                    c.distance_miles = distance_from_area(found, answer) if answer else None
    candidates.sort(key=lambda c: rank(c, criteria, state.get("kinds", {})))
    return {"shortlist": candidates}


def find_websites(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D8] One model call: suggest homepages for top companies that have none. Every
    suggestion is visited in the next step, so only real, matching sites get a check."""
    services = runtime.context
    candidates = [c.model_copy() for c in state.get("shortlist", [])]
    missing = [c for c in candidates[:MAX_SITE_CHECKS] if not c.website]
    with services.log.step("D8 find_websites", [c.name for c in missing]) as step:
        if missing:
            user = company_list(missing, sources_by_id(state))
            pages = by_name(ask_about(services, step, Homepages, WEBSITES_SYSTEM, user))
            for c in missing:
                if (page := pages.get(normalized(c.name))) and page.website:
                    c.website = homepage(page.website)
    return {"shortlist": candidates}


def result_group(match: Match) -> int:
    """0: verified and local, 1: verified elsewhere, 2: website couldn't be confirmed.
    Problem websites go last so the top of the list is what we could check."""
    if match.site.status != "confirmed":
        return 2
    return 0 if match.candidate.area == "in_area" else 1


def check_sites(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    """[D9] Code: visit the top websites, rank by area, size fit, product company, and
    website result, and keep the best 12 (local companies first)."""
    services = runtime.context
    criteria = state["criteria"]
    kinds = state.get("kinds", {})
    to_check = state.get("shortlist", [])[:MAX_SITE_CHECKS]
    with services.log.step("D9 check_sites", [c.website for c in to_check]) as step:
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
                    # "services" companies were already removed at D8 (classify).
                    kind=cast(KindCheck, kind.kind) if kind else "unknown",
                    summary=kind.summary if kind else None,
                )
            )
        matches.sort(key=lambda m: (result_group(m), *rank(m.candidate, criteria, kinds)))
        shown = matches[:MAX_MATCHES]  # grouped (see result_group); the page sorts within
        step.output = "; ".join(
            f"{m.candidate.name}: {m.candidate.area}, {m.site.status}, {m.size_fit}, {m.kind}"
            for m in matches
        )
    return {"matches": shown}


def size_value(employees: str | None) -> float | None:
    """A number to sort by: the middle of the range ('51-200' -> 125.5)."""
    bounds = employee_range(employees) if employees else None
    return (bounds[0] + bounds[1]) / 2 if bounds else None


def match_view(match: Match, sources: dict[int, Source]) -> dict[str, Any]:
    """Everything shown about one company, decided once for the terminal and the web page."""
    c = match.candidate
    status = match.site.status
    # A suggested website that didn't open could be anyone's: shown only if its address
    # holds the company's name (debug round, 2026-11-01: "SpotOn" got meetoptima.com, an
    # address no source gave).
    if status in ("blocked", "unreachable") and not name_in_address(c.name, c.website or ""):
        status = "name_not_in_address"
    if c.does:
        does, does_is_ai = c.does, False
    elif match.summary:
        does, does_is_ai = match.summary, True
    else:
        does, does_is_ai = None, False
    return {
        "name": c.name,
        "website": c.website if c.website and status in SHOW_WEBSITE else None,
        "site_status": status,
        "site_label": SITE_LABELS[status].format(domain=match.site.redirected_to),
        "does": does,
        "does_is_ai": does_is_ai,
        "maybe_services": match.kind == "unclear",
        "location": c.location or c.location_estimate,
        "location_is_ai": not c.location and bool(c.location_estimate),
        "area_label": AREA_LABELS.get(c.area),
        "employees": c.employees or c.employees_estimate,
        "employees_is_ai": not c.employees and bool(c.employees_estimate),
        # For sorting and grouping on the page.
        "is_local": c.area == "in_area",
        "group": result_group(match),
        "distance_miles": round(c.distance_miles) if c.distance_miles is not None else None,
        "size_value": size_value(c.employees or c.employees_estimate),
        "mentions": len(c.source_ids),
        "size_fit": match.size_fit,
        "size_label": SIZE_LABELS.get(match.size_fit),
        "named_in": [
            {"id": i, "title": sources[i].title, "url": sources[i].url} for i in c.source_ids
        ],
        # Research needs the company's own, checked website.
        "research_website": domain_of(c.website) if status == "confirmed" and c.website else None,
    }


NEARBY_MILES = 5
ESTIMATE_MARK = "≈"
ESTIMATE_LEGEND = f"{ESTIMATE_MARK} marks an AI estimate where the sources didn't say."


def distance_text(miles: int) -> str:
    return f"under {NEARBY_MILES} mi away" if miles < NEARBY_MILES else f"{miles:,} mi away"


def fact_text(value: str | None, is_estimate: bool, sources: str) -> str:
    """'≈ Moline, Illinois' for an estimate, 'Urbana, IL [2]' for a sourced fact."""
    if not value:
        return "not found"
    if is_estimate:
        return f"{ESTIMATE_MARK} {value}"
    return f"{value} {sources}"


def render_match(n: int, view: dict[str, Any], cite: Citer) -> list[str]:
    website = f"{view['website']} " if view["website"] else ""
    ids = [source["id"] for source in view["named_in"]]
    named_in = "; ".join(f"{s['title']} {cite([s['id']])}" for s in view["named_in"])
    cited = cite(ids)
    does = fact_text(view["does"], view["does_is_ai"], cited)
    if view["maybe_services"]:
        does += UNCLEAR_NOTE
    location = [fact_text(view["location"], view["location_is_ai"], cited)]
    if view["distance_miles"] is not None:
        location.append(distance_text(view["distance_miles"]))
    if view["area_label"]:
        location.append(view["area_label"])
    size = [fact_text(view["employees"], view["employees_is_ai"], cited)]
    if view["size_label"]:
        size.append(view["size_label"])
    lines = [
        f"{n}. **{view['name']}** — {website}({view['site_label']})",
        f"   - What it does: {does}",
        f"   - Named in: {named_in}",
        f"   - Based in: {' · '.join(location)}",
        f"   - Employees: {' · '.join(size)}",
    ]
    if view["research_website"]:
        lines.append(
            f'   - Research it: `uv run python -m firmfinds research "{view["name"]}" '
            f"{view['research_website']}`"
        )
    return lines + [""]


def nothing_local_note(criteria: DiscoveryCriteria, matches: list[Match]) -> str | None:
    """Said plainly when every result is based outside the requested area."""
    if matches and all(m.candidate.area in AREA_LABELS for m in matches):
        return (
            f"No {criteria.industry} companies based in {criteria.location} were found in "
            "the sources. These are the closest matches from elsewhere."
        )
    return None


def group_headings(location: str) -> dict[int, str]:
    """Headlines shown where the list moves into a later result_group."""
    return {1: f"Based outside {location}", 2: "Couldn't confirm the website"}


def render_discovery(state: DiscoveryState) -> str:
    matches = state.get("matches", [])
    lines = [f"# Discovery: {describe_criteria(state['criteria'])}", ""]
    if matches:
        lines.append(
            f"{len(matches)} companies. Numbers in [brackets] are sources. {ESTIMATE_LEGEND}"
        )
        if note := nothing_local_note(state["criteria"], matches):
            lines += ["", f"**{note}**"]
    else:
        lines.append(
            "No matching companies found in the sources. Try a broader industry or a larger area."
        )
    lines.append("")
    sources = sources_by_id(state)
    views = [match_view(match, sources) for match in matches]
    cite = Citer()  # sources are numbered in the order the cards cite them
    headings = group_headings(state["criteria"].location)
    for n, view in enumerate(views, start=1):
        if n > 1 and view["group"] != views[n - 2]["group"]:
            lines += [f"## {headings[view['group']]}", ""]
        lines += render_match(n, view, cite)
    if errors := state.get("errors"):
        lines += ["## Problems", ""] + [f"- {e}" for e in errors] + [""]
    lines += ["## Sources", ""]
    lines += [
        f"[{number}] {sources[source_id].title} — {sources[source_id].url}  "
        for source_id, number in sorted(cite.numbers.items(), key=lambda item: item[1])
    ]
    return "\n".join(lines).rstrip() + "\n"


def finalize_discovery(state: DiscoveryState, runtime: Runtime[Services]) -> dict:
    with runtime.context.log.step("D10 finalize", "") as step:
        markdown = render_discovery(state)
        step.output = f"{len(markdown)} characters"
    return {"markdown": markdown}


# ----- Graph -----


def build_discovery_graph():
    graph = StateGraph(DiscoveryState, context_schema=Services)
    graph.add_node("plan_queries", plan_discovery_queries)
    # Task nodes take (task, runtime), which LangGraph supports but its type hints don't
    # describe, so the type checker is told to skip these lines.
    graph.add_node("search", search)  # pyright: ignore[reportArgumentType]
    graph.add_node("read_list_pages", read_list_pages)
    graph.add_node("discovery_expert", discovery_expert)
    graph.add_node("shortlist", shortlist)
    graph.add_node("classify", classify)
    graph.add_node("estimate", estimate)
    graph.add_node("find_websites", find_websites)
    graph.add_node("check_sites", check_sites)
    graph.add_node("finalize", finalize_discovery)

    graph.add_edge(START, "plan_queries")
    graph.add_conditional_edges("plan_queries", send_searches, ["search"])
    graph.add_edge("search", "read_list_pages")
    graph.add_edge("read_list_pages", "discovery_expert")
    graph.add_edge("discovery_expert", "shortlist")
    graph.add_edge("shortlist", "classify")
    graph.add_edge("classify", "estimate")
    graph.add_edge("estimate", "find_websites")
    graph.add_edge("find_websites", "check_sites")
    graph.add_edge("check_sites", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()


def run_discovery(criteria: DiscoveryCriteria, services: Services) -> DiscoveryState:
    state = build_discovery_graph().invoke({"criteria": criteria}, context=services)
    return cast(DiscoveryState, state)


def save_discovery_run(state: DiscoveryState, services: Services) -> Path:
    """Save the run log and short list to runs/; returns the log path."""
    return services.log.save(services.budget, {"discovery.md": state["markdown"]})
