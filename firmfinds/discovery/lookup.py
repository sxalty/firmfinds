"""Find a company's website from its name, so users don't have to look it up.

    a well-known company: answered from the known_websites table, no AI call (free)
    → model suggests up to 3 homepages (1 AI call)
    → code visits each and keeps those that open and mention the name, and a site that
      refuses visits if its address is exactly the name; an exact address comes first and
      rules out sites not named like the company (free)
    → if none do, but a site refuses automated visits and its address holds the name:
      offered all the same, for the user to confirm like any match (free)
    → if none do, but a site mentions the name the model gave (a misspelling such as
      "Datadg" -> Datadog): "Did you mean…?" (free; the user may keep the typed name)
    → only if none of these: one web search (1 Tavily credit), keeping sites that open,
      mention the name, and hold it in their address (not tavily.com or wikipedia.org)
    → the user confirms the match (or picks one) before any research is spent

Several matches mean several companies share the name ("Mercury"), so the user chooses.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from firmfinds.core.budget import Budget
from firmfinds.core.models import (
    HomepageOptions,
    SearchQuery,
    SiteCheck,
    WebsiteLookup,
    WebsiteMatch,
)
from firmfinds.core.run_log import StepRecord
from firmfinds.core.steps import WEBSITE_LOOKUP
from firmfinds.core.urls import domain_of
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.discovery.websites import homepage, name_in_address, name_is_address, normalized
from firmfinds.research.prompts import FIND_WEBSITE_SYSTEM
from firmfinds.services import Services

MAX_OPTIONS = 3
MAX_SEARCH_RESULTS = 5


def lookup_budget() -> Budget:
    """1 AI call, and 1 search credit only if the model's suggestions fail."""
    return Budget(max_credits=1, max_llm_calls=1, max_seconds=30, pool_credits={})


def visited_sites(
    services: Services, name: str | None, suggestions: list[tuple[str, str]]
) -> list[tuple[WebsiteMatch, SiteCheck]]:
    """Visit each suggested (company, url) once and say what each visit found: whether
    it opened and mentions `name`, or, when `name` is None, the suggested company's own."""
    unique: dict[str, tuple[str, str]] = {}
    for company, url in suggestions:
        if (site := homepage(url)) and domain_of(site) not in unique:
            unique[domain_of(site)] = (company, site)

    def check(pair: tuple[str, str]):
        company, site = pair
        return services.check_site(site, name or company)

    with ThreadPoolExecutor(max_workers=MAX_SEARCH_RESULTS) as pool:
        results = list(pool.map(check, unique.values()))
    return [
        (WebsiteMatch(company=company, website=domain), result.status)
        for (domain, (company, _)), result in zip(unique.items(), results, strict=True)
    ]


def checked_sites(
    services: Services, name: str | None, suggestions: list[tuple[str, str]]
) -> list[WebsiteMatch]:
    """The suggested sites that open and mention the name."""
    visited = visited_sites(services, name, suggestions)
    return [match for match, status in visited if status == "confirmed"][:MAX_OPTIONS]


def unchecked_sites(name: str, visited: list[tuple[WebsiteMatch, SiteCheck]]) -> list[WebsiteMatch]:
    """Sites that refused our visit but hold the typed name in their address: meta.com
    for "Meta" (2026-11-03: Meta refuses every automated visit, so the model's right
    answer was dropped and a search offered tavily.com and Wikipedia instead)."""
    return [
        match
        for match, status in visited
        if status == "blocked" and name_in_address(name, match.website)
    ][:MAX_OPTIONS]


def best_matches(name: str, visited: list[tuple[WebsiteMatch, SiteCheck]]) -> list[WebsiteMatch]:
    """The sites to offer, best first. A site named exactly like the company beats one that
    only opens and mentions it, even if it refuses our visit: Metals Focus and Qualcomm
    mention "Meta", and meta.com refuses automated visits (2026-11-04)."""
    confirmed = [match for match, status in visited if status == "confirmed"]
    exact = [
        match
        for match, status in visited
        if status in ("confirmed", "blocked") and name_is_address(name, match.website)
    ]
    if not exact:
        return confirmed[:MAX_OPTIONS]
    also_named = [m for m in confirmed if m not in exact and name_in_address(name, m.website)]
    return [*exact, *also_named][:MAX_OPTIONS]


def find_company_websites(
    name: str,
    services: Services,
    may_search: Callable[[], bool] = lambda: True,
    known: KnownWebsites | None = None,
) -> WebsiteLookup:
    """`known` answers well-known companies, the same every time and free. `may_search` is
    asked before the paid fallback search (1 Tavily credit); when it says no, the user is
    asked to type the website instead."""
    if known and (match := known.find(name)):
        return WebsiteLookup(matches=[match])
    step = StepRecord(name=WEBSITE_LOOKUP.name, started_at="", input=name)
    model_answered = True
    try:
        answer = services.llm.structured(HomepageOptions, FIND_WEBSITE_SYSTEM, name, step)
        suggestions = [(option.company, option.website) for option in answer.options]
    except Exception:
        suggestions = []  # the search below still has a chance
        model_answered = False
    suggestions = suggestions[:MAX_OPTIONS]
    visited = visited_sites(services, name, suggestions)
    if matches := best_matches(name, visited):
        return WebsiteLookup(matches=matches)
    if unchecked := unchecked_sites(name, visited):
        return WebsiteLookup(matches=unchecked)  # no search credit spent
    # The model may have read a misspelling as the company it meant ("Datadg" -> Datadog).
    respelled = [(company, url) for company, url in suggestions if not same_name(company, name)]
    if did_you_mean := checked_sites(services, None, respelled):
        return WebsiteLookup(matches=[], did_you_mean=did_you_mean)  # no search credit spent
    if not may_search():
        return WebsiteLookup(matches=[], unsure=not model_answered)
    results = services.search.search(
        SearchQuery(group="overview", query=f"{name} official website"), step
    )
    # Only sites named like the company: directories and encyclopedias (tavily.com,
    # wikipedia.org, trustpilot.com) mention every name they list.
    found = [(r.title, r.url) for r in results[:MAX_SEARCH_RESULTS] if name_in_address(name, r.url)]
    return WebsiteLookup(matches=checked_sites(services, name, found))


def same_name(company: str, name: str) -> bool:
    return normalized(company) == normalized(name)
