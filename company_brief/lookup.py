"""Find a company's website from its name, so users don't have to look it up.

    model suggests up to 3 homepages (1 Gemini call)
    → code visits each and keeps those that open and mention the name (free)
    → only if none check out: one web search (1 Tavily credit), same check
    → the user confirms the match (or picks one) before any research is spent

Several matches mean several companies share the name ("Mercury"), so the user chooses.
"""

from concurrent.futures import ThreadPoolExecutor

from company_brief.models import HomepageOptions, SearchQuery, WebsiteMatch
from company_brief.prompts import FIND_WEBSITE_SYSTEM
from company_brief.services import Budget, Services, StepRecord
from company_brief.urls import domain_of
from company_brief.websites import homepage

MAX_OPTIONS = 3
MAX_SEARCH_RESULTS = 5


def lookup_budget() -> Budget:
    """1 Gemini call, and 1 search credit only if the model's suggestions fail."""
    return Budget(max_credits=1, max_llm_calls=1, max_seconds=30, pool_credits={})


def checked_sites(
    services: Services, name: str, suggestions: list[tuple[str, str]]
) -> list[WebsiteMatch]:
    """Visit each suggested (company, url) once; keep sites that open and mention the name."""
    unique: dict[str, tuple[str, str]] = {}
    for company, url in suggestions:
        if (site := homepage(url)) and domain_of(site) not in unique:
            unique[domain_of(site)] = (company, site)
    with ThreadPoolExecutor(max_workers=MAX_SEARCH_RESULTS) as pool:
        results = list(pool.map(lambda pair: services.check_site(pair[1], name), unique.values()))
    return [
        WebsiteMatch(company=company, website=domain, checked=True)
        for (domain, (company, _)), result in zip(unique.items(), results, strict=True)
        if result.status == "confirmed"
    ][:MAX_OPTIONS]


def find_company_websites(name: str, services: Services) -> list[WebsiteMatch]:
    step = StepRecord(name="website lookup", started_at="", input=name)
    try:
        answer = services.llm.structured(HomepageOptions, FIND_WEBSITE_SYSTEM, name, step)
        suggestions = [(option.company, option.website) for option in answer.options]
    except Exception:
        suggestions = []  # the search below still has a chance
    if matches := checked_sites(services, name, suggestions[:MAX_OPTIONS]):
        return matches
    results = services.search.search(
        SearchQuery(group="overview", query=f"{name} official website"), step
    )
    return checked_sites(services, name, [(r.title, r.url) for r in results[:MAX_SEARCH_RESULTS]])
