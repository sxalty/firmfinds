from company_brief.lookup import find_company_websites
from company_brief.models import SiteResult
from company_brief.services import Budget, RunLog, Services
from tests.fakes import FakeLLM, FakeSearch


def lookup(name, options=None, real_sites=()):
    """Run a lookup where only the domains in real_sites open and mention the name."""
    search = FakeSearch()
    visited = []

    def check_site(url, company):
        visited.append(url)
        found = any(site in url for site in real_sites)
        return SiteResult(status="confirmed" if found else "name_not_on_page")

    services = Services(
        search=search,
        llm=FakeLLM(website_options={name: options or []}),
        budget=Budget(),
        log=RunLog(name, echo=lambda _: None),
        check_site=check_site,
    )
    return find_company_websites(name, services), search.queries, visited


def test_the_models_suggestion_is_used_once_its_site_checks_out():
    matches, searches, _ = lookup(
        "Datadog", [("Datadog", "https://www.datadoghq.com/about")], real_sites=["datadoghq.com"]
    )

    assert [(m.company, m.website, m.checked) for m in matches] == [
        ("Datadog", "datadoghq.com", True)
    ]
    assert searches == []  # no credit spent


def test_companies_sharing_a_name_are_all_offered():
    matches, _, _ = lookup(
        "Mercury",
        [
            ("Mercury (banking)", "mercury.com"),
            ("Mercury Insurance", "mercuryinsurance.com"),
            ("Mercury (duplicate)", "https://www.mercury.com/"),
        ],
        real_sites=["mercury.com", "mercuryinsurance.com"],
    )

    assert [m.website for m in matches] == ["mercury.com", "mercuryinsurance.com"]


def test_a_web_search_is_the_fallback_when_suggestions_fail():
    matches, searches, _ = lookup(
        "Tiny Startup", [("Tiny Startup", "tinystartup.com")], real_sites=["news.example"]
    )

    assert searches == ["Tiny Startup official website"]
    assert matches and matches[0].website == "news.example"


def test_nothing_found_returns_no_matches():
    matches, searches, _ = lookup("Zzqx Nonexistent Co")

    assert matches == []
    assert len(searches) == 1


def test_unsafe_suggestions_are_never_visited():
    _, _, visited = lookup(
        "Acme", [("Acme", "http://localhost:8000"), ("Acme", "https://10.0.0.1")]
    )

    assert not any("localhost" in url or "10.0.0.1" in url for url in visited)
