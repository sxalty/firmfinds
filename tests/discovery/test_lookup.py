from firmfinds.core.budget import Budget
from firmfinds.core.models import SiteResult
from firmfinds.core.run_log import RunLog
from firmfinds.discovery.lookup import find_company_websites
from firmfinds.services import Services
from tests.fakes import FakeLLM, FakeSearch


def lookup(name, options=None, real_sites=(), pages=None):
    """Run a lookup where only the domains in real_sites open and mention the name, and
    `pages` maps other domains to the one name printed on them."""
    search = FakeSearch()
    visited = []

    def check_site(url, company):
        visited.append(url)
        found = any(site in url for site in real_sites) or any(
            site in url and printed == company for site, printed in (pages or {}).items()
        )
        return SiteResult(status="confirmed" if found else "name_not_on_page")

    services = Services(
        search=search,
        llm=FakeLLM(website_options={name: options or []}),
        budget=Budget(),
        log=RunLog(name, echo=lambda _: None),
        check_site=check_site,
    )
    found = find_company_websites(name, services)
    return found.matches, search.queries, visited, found.did_you_mean


def test_the_models_suggestion_is_used_once_its_site_checks_out():
    matches, searches, _, _ = lookup(
        "Datadog", [("Datadog", "https://www.datadoghq.com/about")], real_sites=["datadoghq.com"]
    )

    assert [(m.company, m.website, m.checked) for m in matches] == [
        ("Datadog", "datadoghq.com", True)
    ]
    assert searches == []  # no credit spent


def test_companies_sharing_a_name_are_all_offered():
    matches, _, _, _ = lookup(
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
    matches, searches, _, _ = lookup(
        "Tiny Startup", [("Tiny Startup", "tinystartup.com")], real_sites=["news.example"]
    )

    assert searches == ["Tiny Startup official website"]
    assert matches and matches[0].website == "news.example"


def test_nothing_found_returns_no_matches():
    matches, searches, _, _ = lookup("Zzqx Nonexistent Co")

    assert matches == []
    assert len(searches) == 1


def test_unsafe_suggestions_are_never_visited():
    _, _, visited, _ = lookup(
        "Acme", [("Acme", "http://localhost:8000"), ("Acme", "https://10.0.0.1")]
    )

    assert not any("localhost" in url or "10.0.0.1" in url for url in visited)


def test_a_misspelled_name_gets_a_did_you_mean_without_a_search():
    # Suggest the company that was meant ("Datadg" -> Datadog), at no extra cost.
    matches, searches, _, did_you_mean = lookup(
        "Datadg",
        [("Datadog", "https://www.datadoghq.com")],
        pages={"datadoghq.com": "Datadog"},
    )

    assert matches == []
    assert [(m.company, m.website) for m in did_you_mean] == [("Datadog", "datadoghq.com")]
    assert searches == []  # the fallback search, and its credit, is skipped


def test_a_correct_name_is_never_offered_as_a_correction():
    # The model gave the typed name back with different letter case, and the site prints
    # that spelling: not a misspelling, so no "Did you mean" (a fake-bug run showed the
    # old version of this test passed for another reason).
    matches, searches, _, did_you_mean = lookup(
        "Tiny Startup",
        [("Tiny startup", "tinystartup.com")],
        pages={"tinystartup.com": "Tiny startup"},
    )

    assert did_you_mean == []
    assert searches == ["Tiny Startup official website"]


def test_when_the_ai_fails_the_lookup_still_searches(tmp_path):
    class BrokenLLM(FakeLLM):
        def structured(self, schema, system, user, step):
            raise RuntimeError("503 UNAVAILABLE")

    search = FakeSearch()
    services = Services(
        search=search,
        llm=BrokenLLM(),
        budget=Budget(),
        log=RunLog("lookup", runs_dir=tmp_path, echo=lambda line: None),
        check_site=lambda url, name: SiteResult(status="confirmed"),
    )

    find_company_websites("Acme", services)

    assert search.queries  # fell back to one web search
