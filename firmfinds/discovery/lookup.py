"""Find a company's website from its name, so users don't have to look it up.

    model suggests up to 3 homepages (1 AI call)
    → code visits each and keeps those that open and mention the name (free)
    → if none do, but a site mentions the name the model gave (a misspelling such as
      "Datadg" -> Datadog): "Did you mean…?" (free; the user may keep the typed name)
    → only if neither: one web search (1 Tavily credit), same check
    → the user confirms the match (or picks one) before any research is spent

Several matches mean several companies share the name ("Mercury"), so the user chooses.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from firmfinds.core.budget import Budget
from firmfinds.core.models import HomepageOptions, SearchQuery, WebsiteLookup, WebsiteMatch
from firmfinds.core.run_log import StepRecord
from firmfinds.core.urls import domain_of
from firmfinds.discovery.websites import homepage, normalized
from firmfinds.research.prompts import FIND_WEBSITE_SYSTEM
from firmfinds.services import Services

MAX_OPTIONS = 3
MAX_SEARCH_RESULTS = 5


def lookup_budget() -> Budget:
    """1 AI call, and 1 search credit only if the model's suggestions fail."""
    return Budget(max_credits=1, max_llm_calls=1, max_seconds=30, pool_credits={})


def checked_sites(
    services: Services, name: str | None, suggestions: list[tuple[str, str]]
) -> list[WebsiteMatch]:
    """Visit each suggested (company, url) once; keep sites that open and mention `name`,
    or, when `name` is None, the suggested company's own name."""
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
        WebsiteMatch(company=company, website=domain, checked=True)
        for (domain, (company, _)), result in zip(unique.items(), results, strict=True)
        if result.status == "confirmed"
    ][:MAX_OPTIONS]


def find_company_websites(
    name: str, services: Services, may_search: Callable[[], bool] = lambda: True
) -> WebsiteLookup:
    """`may_search` is asked before the paid fallback search (1 Tavily credit); when it
    says no, the user is asked to type the website instead."""
    step = StepRecord(name="website lookup", started_at="", input=name)
    model_answered = True
    try:
        answer = services.llm.structured(HomepageOptions, FIND_WEBSITE_SYSTEM, name, step)
        suggestions = [(option.company, option.website) for option in answer.options]
    except Exception:
        suggestions = []  # the search below still has a chance
        model_answered = False
    suggestions = suggestions[:MAX_OPTIONS]
    if matches := checked_sites(services, name, suggestions):
        return WebsiteLookup(matches=matches)
    # The model may have read a misspelling as the company it meant ("Datadg" -> Datadog).
    respelled = [(company, url) for company, url in suggestions if not same_name(company, name)]
    if did_you_mean := checked_sites(services, None, respelled):
        return WebsiteLookup(matches=[], did_you_mean=did_you_mean)  # no search credit spent
    if not may_search():
        return WebsiteLookup(matches=[], unsure=not model_answered)
    results = services.search.search(
        SearchQuery(group="overview", query=f"{name} official website"), step
    )
    sites = checked_sites(services, name, [(r.title, r.url) for r in results[:MAX_SEARCH_RESULTS]])
    return WebsiteLookup(matches=sites)


def same_name(company: str, name: str) -> bool:
    return normalized(company) == normalized(name)
