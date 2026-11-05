from firmfinds.core.budget import Budget
from firmfinds.core.models import SiteResult
from firmfinds.core.run_log import RunLog
from firmfinds.discovery.known_websites import KnownWebsites, known_name_key
from firmfinds.discovery.lookup import find_company_websites
from firmfinds.services import Services
from tests.fakes import FakeLLM, FakeSearch


def lookup(name, options=None, real_sites=(), pages=None, blocking=()):
    """Run a lookup where only the domains in real_sites open and mention the name,
    `pages` maps other domains to the one name printed on them, and the domains in
    `blocking` refuse automated visits."""
    search = FakeSearch()
    visited = []

    def check_site(url, company):
        visited.append(url)
        if any(site in url for site in blocking):
            return SiteResult(status="blocked")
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

    assert [(m.company, m.website) for m in matches] == [("Datadog", "datadoghq.com")]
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
        "Acme", [("Acme", "acme-corp.com")], real_sites=["acme.example"]
    )

    assert searches == ["Acme official website"]
    assert [m.website for m in matches] == ["acme.example"]


def test_the_search_never_offers_directories_that_mention_the_name():
    # "Meta" (2026-11-03): tavily.com and wikipedia.org mention every company they list.
    matches, _, visited, _ = lookup("Acme", real_sites=["news.example", "acme.example"])

    assert [m.website for m in matches] == ["acme.example"]
    assert not any("news.example" in url for url in visited)


def test_a_site_that_refuses_visits_is_offered_when_named_like_the_company():
    # Meta refuses every automated visit, so meta.com was dropped and a search offered
    # tavily.com and Wikipedia instead (2026-11-03).
    matches, searches, _, _ = lookup(
        "Meta", [("Meta Platforms", "https://www.meta.com")], blocking=["meta.com"]
    )

    assert [m.website for m in matches] == ["meta.com"]
    assert searches == []  # no credit spent


def test_a_checked_site_is_preferred_over_a_refusing_one_merely_holding_the_name():
    matches, _, _, _ = lookup(
        "Acme",
        [("Acme Labs", "acmelabs.com"), ("Acme", "acme.com")],
        real_sites=["acme.com"],
        blocking=["acmelabs.com"],
    )

    assert [m.website for m in matches] == ["acme.com"]


def test_the_companys_exact_address_comes_first_even_if_it_refuses_visits():
    # Metals Focus and Qualcomm opened and mentioned "Meta", so they beat meta.com, which
    # refuses automated visits (2026-11-04). Qualcomm's address doesn't hold the name at all.
    matches, _, _, _ = lookup(
        "Meta",
        [
            ("Metals Focus", "metalsfocus.com"),
            ("Qualcomm", "qualcomm.com"),
            ("Meta", "meta.com"),
        ],
        real_sites=["metalsfocus.com", "qualcomm.com"],
        blocking=["meta.com"],
    )

    assert [m.website for m in matches] == ["meta.com", "metalsfocus.com"]


def test_a_site_not_named_like_the_company_is_still_found_when_nothing_is():
    # Block's site is squareup.com: with no address holding the name, a site that opens and
    # mentions it is the best there is.
    matches, _, _, _ = lookup("Block", [("Block", "squareup.com")], real_sites=["squareup.com"])

    assert [m.website for m in matches] == ["squareup.com"]


def test_companies_sharing_a_name_are_all_offered_exact_address_first():
    matches, _, _, _ = lookup(
        "Mercury",
        [("Mercury Insurance", "mercuryinsurance.com"), ("Mercury", "mercury.com")],
        real_sites=["mercuryinsurance.com", "mercury.com"],
    )

    assert [m.website for m in matches] == ["mercury.com", "mercuryinsurance.com"]


def test_a_refusing_site_named_otherwise_could_be_anyones():
    # Like Find companies: a site we can't open is offered only if its address holds
    # the name ("SpotOn" -> meetoptima.com was not SpotOn's).
    matches, searches, _, _ = lookup(
        "SpotOn", [("SpotOn", "meetoptima.com")], blocking=["meetoptima.com"]
    )

    assert matches == []
    assert searches == ["SpotOn official website"]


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


class KnownTable:
    """The known_websites table in memory."""

    def __init__(self, rows=None, fail=False):
        self.rows = rows or {}
        self.fail = fail

    def run(self, query, values):
        if self.fail:
            raise ConnectionError("database unreachable")
        row = self.rows.get(values[0])
        return [row] if row else []


def services_with(llm):
    return Services(
        search=FakeSearch(),
        llm=llm,
        budget=Budget(),
        log=RunLog("t", echo=lambda _: None),
        check_site=lambda url, company: SiteResult(status="confirmed"),
    )


def test_a_listed_company_never_asks_the_ai_or_visits_a_site():
    def fail(*args):
        raise AssertionError("must not be called")

    services = services_with(FakeLLM())
    services.check_site = fail
    services.llm.structured = fail
    known = KnownWebsites(KnownTable({"meta": ("Meta", "meta.com")}))

    found = find_company_websites("Meta", services, known=known)

    assert [(m.company, m.website) for m in found.matches] == [("Meta", "meta.com")]


def test_a_company_not_on_the_list_goes_to_the_ai():
    llm = FakeLLM(website_options={"Acme": [("Acme", "https://acme.example")]})

    found = find_company_websites("Acme", services_with(llm), known=KnownWebsites(KnownTable()))

    assert [m.website for m in found.matches] == ["acme.example"]


def test_a_database_problem_goes_to_the_ai():
    llm = FakeLLM(website_options={"Meta": [("Meta", "https://meta.example")]})
    known = KnownWebsites(KnownTable(fail=True))

    found = find_company_websites("Meta", services_with(llm), known=known)

    assert [m.website for m in found.matches] == ["meta.example"]


def test_a_name_gets_one_key_however_it_is_typed():
    for typed in ("Apple", "apple", "Apple Inc.", "The Apple Company", "  APPLE, Inc "):
        assert known_name_key(typed) == "apple"
    assert known_name_key("Coca-Cola Company") == "coca cola"
