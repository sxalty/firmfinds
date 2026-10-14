import pytest

from company_brief.discovery import (
    clean_criteria,
    employee_range,
    is_service_firm,
    run_discovery,
    size_bracket,
)
from company_brief.models import Candidate, SiteResult
from company_brief.research import InvalidInput
from company_brief.websites import homepage, lands_elsewhere, name_on_page, verify_website
from tests.fakes import FakeLLM, fake_services, site_result

CRITERIA = clean_criteria("B2B SaaS", "Minnesota Twin Cities", "100-200")


def company(name, website=None, employees=None, source_ids=(1,)):
    return Candidate(
        name=name,
        website=website,
        employees=employees,
        location="Minneapolis",
        source_ids=list(source_ids),
    )


def discover(tmp_path, candidates, sites=None, **llm_answers):
    llm = FakeLLM(discovery_candidates=candidates, **llm_answers)
    services, _ = fake_services(tmp_path, llm=llm, sites=sites)
    return run_discovery(CRITERIA, services)


def test_candidates_are_deduplicated_checked_and_ranked(tmp_path):
    state = discover(
        tmp_path,
        [
            company("Big Corp", "big.example", "5,000"),
            company("Northwind Software", "https://www.northwind.example/about", "150"),
            company("northwind software", "northwind.example"),  # duplicate
            company("Ghost Inc", "ghost.example", source_ids=[99]),  # no real source
            company("Lakes Labs", "lakes.example", "51-200"),
            company("Quiet Co"),
            company("Fifth Co", "fifth.example"),
        ],
        sites={"Lakes Labs": "name_not_on_page"},
    )

    ranked = [(m.candidate.name, m.site.status, m.size_fit) for m in state["matches"]]

    # Size fit first, then whether the website checked out.
    assert ranked == [
        ("Northwind Software", "confirmed", "in_range"),
        ("Lakes Labs", "name_not_on_page", "in_range"),
        ("Fifth Co", "confirmed", "unknown"),
        ("Quiet Co", "missing", "unknown"),
        ("Big Corp", "confirmed", "outside_range"),
    ]


def test_short_list_shows_evidence_labels_and_how_to_research(tmp_path):
    markdown = discover(
        tmp_path,
        [
            company("Northwind Software", "https://www.northwind.example/about", "150").model_copy(
                update={"does": "Workflow software for retailers"}
            ),
            company("Big Corp", "big.example", "5,000", source_ids=[2]),
            company("Quiet Co"),
        ],
    )["markdown"]

    assert markdown.startswith("# Discovery: B2B SaaS · Minnesota Twin Cities · 100-200 employees")
    assert "1. **Northwind Software** — https://www.northwind.example (✓ site checked)" in markdown
    assert "   - What it does: Workflow software for retailers" in markdown
    # No source says what Quiet Co does, so the model's summary is shown, labeled.
    assert "   - What it does (AI summary, not from a source): Quiet Co software" in markdown
    assert "Employees: 150 (in your range)" in markdown
    assert "Employees: 5,000 (⚠ outside your range)" in markdown
    assert "**Quiet Co** — (website not found)" in markdown
    # The reason comes from the sources, not the model: the lists that name the company.
    assert "   - Named in: overview story 0 [1]" in markdown
    assert 'research "Northwind Software" northwind.example`' in markdown
    assert "## Sources" in markdown and "[2] " in markdown


def test_unchecked_sites_rank_below_checked_ones_but_stay_visible(tmp_path):
    # Regression: hiding unchecked sites once 5 were checked left only one source's
    # companies on the list.
    names = [f"Company {n}" for n in range(6)]
    state = discover(
        tmp_path,
        [company("Shaky Co")] + [company(name, f"c{n}.example") for n, name in enumerate(names)],
    )

    assert [m.candidate.name for m in state["matches"]] == [*names, "Shaky Co"]


def test_no_candidates_says_what_to_try(tmp_path):
    markdown = discover(tmp_path, [])["markdown"]

    assert "No matching companies found in the sources. Try a broader industry" in markdown


@pytest.mark.parametrize(
    "size, expected",
    [
        ("100-200", (100, 200)),
        ("100 to 200", (100, 200)),
        ("100–200 employees", (100, 200)),
        ("1,000-5,000", (1000, 5000)),
        ("150", (150, 150)),
        ("200-100", None),
        ("lots", None),
    ],
)
def test_employee_ranges_are_parsed(size, expected):
    assert employee_range(size) == expected


@pytest.mark.parametrize(
    "industry, location, size",
    [
        ("", "Minneapolis", None),
        ("SaaS", "  ", None),
        ("SaaS", "Minneapolis", "lots"),
        ("x" * 81, "Minneapolis", None),
    ],
)
def test_bad_criteria_are_rejected(industry, location, size):
    with pytest.raises(InvalidInput):
        clean_criteria(industry, location, size)


@pytest.mark.parametrize(
    "url, expected",
    [
        ("calabrio.com", "https://calabrio.com"),
        ("http://www.calabrio.com/about", "https://www.calabrio.com"),
        ("https://127.0.0.1/admin", None),  # never visit IP addresses
        ("http://localhost:8000", None),
    ],
)
def test_only_public_https_homepages_are_visited(url, expected):
    assert homepage(url) == expected


def test_company_name_check_ignores_suffixes_and_spacing():
    assert name_on_page("Calabrio, Inc.", "<title>Calabrio | Workforce</title>")
    assert name_on_page("Smart Sheet", "Welcome to Smartsheet")
    assert not name_on_page("Northwind", "<title>Southwind</title>")


def test_missing_or_unsafe_website_is_not_visited():
    assert verify_website(None, "Acme").status == "missing"
    assert verify_website("https://10.0.0.1", "Acme").status == "missing"


def test_only_the_top_candidates_have_their_websites_visited(tmp_path):
    visited = []
    services, _ = fake_services(
        tmp_path,
        llm=FakeLLM(
            discovery_candidates=[company(f"Company {n}", f"c{n}.example") for n in range(20)]
        ),
    )
    services.check_site = lambda url, name: visited.append(name) or site_result(url, "confirmed")

    state = run_discovery(CRITERIA, services)

    assert len(visited) == 12
    assert len(state["matches"]) == 8


@pytest.mark.parametrize(
    "size, bracket",
    [
        ("100-200", "51-200"),
        ("150", "51-200"),
        ("300-1000", "501-1000"),
        ("1-10", "1-10"),
    ],
)
def test_searches_use_the_standard_size_bracket(size, bracket):
    assert size_bracket(clean_criteria("SaaS", "Minneapolis", size)) == bracket


def test_research_command_is_only_offered_for_checked_websites(tmp_path):
    markdown = discover(
        tmp_path,
        [company("Good Co", "good.example"), company("Wrong Co", "wrong.example")],
        sites={"Wrong Co": "name_not_on_page"},
    )["markdown"]

    assert 'research "Good Co" good.example`' in markdown
    assert "Wrong Co" in markdown and 'research "Wrong Co"' not in markdown


def test_service_firms_are_left_out_unless_the_industry_asks_for_them(tmp_path):
    firms = [
        company("Northwind Software").model_copy(update={"does": "Retail workflow software"}),
        company("ELIRE").model_copy(update={"does": "Workday and SaaS consulting partner"}),
        company("Mindset Consulting, LLC"),
    ]

    names = [m.candidate.name for m in discover(tmp_path, firms)["matches"]]

    assert names == ["Northwind Software"]
    consulting = clean_criteria("SaaS consulting", "Minneapolis")
    assert not is_service_firm(firms[1], consulting)


def test_services_firms_are_dropped_and_unclear_ones_flagged(tmp_path):
    state = discover(
        tmp_path,
        [
            company("Ycotek", "ycotek.example"),
            company("Northwind", "nw.example"),
            company("Hrizons", "hrizons.example"),
        ],
        kinds={"Ycotek": "services", "Hrizons": "unclear"},
    )

    assert [(m.candidate.name, m.kind) for m in state["matches"]] == [
        ("Northwind", "product"),
        ("Hrizons", "unclear"),
    ]
    assert "(⚠ may be a services firm)" in state["markdown"]


def test_missing_websites_are_suggested_then_visited(tmp_path):
    visited = []
    llm = FakeLLM(
        discovery_candidates=[company("SportsEngine"), company("Deskera")],
        homepages={"SportsEngine": "https://www.sportsengine.com/about"},
    )
    services, _ = fake_services(tmp_path, llm=llm)
    services.check_site = lambda url, name: (
        visited.append((name, url)) or site_result(url, "confirmed")
    )

    markdown = run_discovery(CRITERIA, services)["markdown"]

    assert ("SportsEngine", "https://www.sportsengine.com") in visited
    assert "**SportsEngine** — https://www.sportsengine.com (✓ site checked)" in markdown
    assert "**Deskera** — (website not found)" in markdown


def test_failed_classify_and_website_calls_keep_every_company(tmp_path):
    class Failing(FakeLLM):
        def structured(self, schema, system, user, step):
            if schema.__name__ in ("CompanyKinds", "Homepages"):
                raise TimeoutError("Gemini timed out")
            return super().structured(schema, system, user, step)

    llm = Failing(discovery_candidates=[company("A Co", "a.example"), company("B Co")])
    services, _ = fake_services(tmp_path, llm=llm)

    state = run_discovery(CRITERIA, services)

    assert [(m.candidate.name, m.kind) for m in state["matches"]] == [
        ("A Co", "unknown"),
        ("B Co", "unknown"),
    ]


def test_sites_that_refuse_automated_visits_are_labeled_blocked(tmp_path):
    markdown = discover(
        tmp_path, [company("Vivial", "vivial.example")], sites={"Vivial": "blocked"}
    )["markdown"]

    assert "**Vivial** — https://vivial.example (⚠ site blocked automatic checks)" in markdown
    assert 'research "Vivial"' not in markdown


def test_acquired_companies_show_where_their_site_now_goes(tmp_path):
    # Manual check: Ability Network's site redirected to Inovalon, Vivial's to Thryv.
    moved = SiteResult(status="redirected", redirected_to="inovalon.com")
    markdown = discover(
        tmp_path,
        [company("Ability Network", "abilitynetwork.example"), company("Live Co", "live.example")],
        sites={"Ability Network": moved},
    )["markdown"]

    assert (
        "2. **Ability Network** — https://abilitynetwork.example "
        "(⚠ now redirects to inovalon.com, may have been acquired)" in markdown
    )
    assert 'research "Ability Network"' not in markdown


def test_website_that_is_not_the_company_is_not_shown(tmp_path):
    # Manual check: StreetSmart's suggested site was a parked GoDaddy domain.
    markdown = discover(
        tmp_path,
        [company("StreetSmart", "streetsmart.example")],
        sites={"StreetSmart": "name_not_on_page"},
    )["markdown"]

    assert "**StreetSmart** — (website not confirmed)" in markdown
    assert "streetsmart.example" not in markdown


def test_sourced_description_is_preferred_over_the_ai_summary(tmp_path):
    described = company("Northwind").model_copy(update={"does": "Retail workflow software"})

    markdown = discover(tmp_path, [described])["markdown"]

    assert "   - What it does: Retail workflow software" in markdown
    assert "AI summary" not in markdown


@pytest.mark.parametrize(
    "site, final, moved",
    [
        ("https://abilitynetwork.com", "https://www.inovalon.com/products/", True),
        ("https://vivial.net", "https://www.thryv.com", True),
        ("https://sportsengine.com", "https://www.sportsengine.com/", False),
        ("https://deskera.com", "https://www.deskera.co.uk", False),
        ("https://jamf.com", "https://www.jamf.com/en/", False),
    ],
)
def test_redirects_to_another_company_are_detected(site, final, moved):
    assert lands_elsewhere(site, final) == moved
