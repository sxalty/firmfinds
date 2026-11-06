import pytest

from firmfinds.core.models import Candidate, CompanyEstimate, SiteResult
from firmfinds.discovery.graph import (
    NO_LIMIT,
    clean_criteria,
    compare_area,
    distance_text,
    employee_range,
    is_service_firm,
    miles_between,
    run_discovery,
    size_bracket,
)
from firmfinds.discovery.websites import (
    homepage,
    lands_elsewhere,
    name_in_address,
    name_on_page,
    verify_website,
)
from firmfinds.research.graph import InvalidInput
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

    # Confirmed websites first, then size fit within each group.
    assert ranked == [
        ("Northwind Software", "confirmed", "in_range"),
        ("Fifth Co", "confirmed", "unknown"),
        ("Big Corp", "confirmed", "outside_range"),
        ("Lakes Labs", "name_not_on_page", "in_range"),
        ("Quiet Co", "missing", "unknown"),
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
    assert "   - What it does: ≈ Quiet Co software" in markdown
    # Sourced facts show their source instead of an estimate mark.
    assert "Employees: 150 [1] · in your range" in markdown
    assert "Employees: 5,000 [2] · ⚠ outside your range" in markdown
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
        # Regression: "500+" was read as exactly 500, so bigger companies were "outside".
        ("500+", (500, NO_LIMIT)),
        ("over 1,000", (1000, NO_LIMIT)),
        ("10,000+ employees", (10000, NO_LIMIT)),
        ("under 50", (1, 50)),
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
    assert len(state["matches"]) == 12


@pytest.mark.parametrize(
    "size, bracket",
    [
        ("100-200", "51-200"),
        ("150", "51-200"),
        ("300-1000", "501-1000"),
        ("1-10", "1-10"),
        ("500+", "501-1000"),
        ("over 1000", "1001-5000"),
        ("under 50", "11-50"),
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
                raise TimeoutError("The AI timed out")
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


def test_an_unopened_website_without_the_company_name_is_not_shown(tmp_path):
    # Debug round (2026-11-01): a Chicago fintech search gave SpotOn the address
    # meetoptima.com, which no source named; it didn't open, so nothing disproved it.
    markdown = discover(
        tmp_path,
        [company("SpotOn", "https://www.meetoptima.com"), company("Enfusion", "enfusion.example")],
        sites={"SpotOn": "unreachable", "Enfusion": "unreachable"},
    )["markdown"]

    assert "meetoptima" not in markdown
    assert "**SpotOn** — (website not confirmed)" in markdown
    assert "**Enfusion** — https://enfusion.example (⚠ site didn't open)" in markdown


@pytest.mark.parametrize(
    "name, url, expected",
    [
        ("SpotOn", "https://www.meetoptima.com", False),
        ("Perforce Software", "https://www.linkedin.com/company/perforce", False),
        ("Zero Hash", "https://zerohash.com", True),
        ("Kin Insurance", "kin.com", True),
        ("Arctic Wolf Networks Inc.", "arcticwolf.com", True),
        ("International Business Machines", "https://www.ibm.com", True),
        ("The Federal Savings Bank", "https://www.fsbnow.com/", True),
        ("Tieto3", "tieto.com", True),
        ("Acme", "", False),
        # The company's own domain under a subdomain (2026-11-04).
        ("Meta", "https://about.meta.com", True),
        ("Deskera", "https://shop.deskera.co.uk", True),
        ("Meta", "https://about.fb.com", False),
        ("Acme", "https://blog.example.com", False),
    ],
)
def test_a_website_address_holds_the_company_name(name, url, expected):
    assert name_in_address(name, url) is expected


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


def bare(name, website):
    """A company a source only mentions: no location or size stated."""
    return Candidate(name=name, website=website, source_ids=[1])


def test_giants_based_elsewhere_drop_below_local_companies(tmp_path):
    # An Urbana-Champaign AgTech search: Microsoft and John Deere topped the list
    # because no source said where anyone was based or how big they were.
    state = discover(
        tmp_path,
        [
            bare("Microsoft", "microsoft.example"),
            bare("EarthSense", "earthsense.example"),
            bare("Local Two", "two.example"),
        ],
        estimates={
            "Microsoft": ("Redmond, Washington", "10,000+", "same_country"),
            "EarthSense": ("Champaign, Illinois", "11-50", "in_area"),
            "Local Two": ("Urbana, Illinois", "51-200", "in_area"),
        },
    )

    # Fewer than 5 local companies, so Microsoft is still shown, last and labeled.
    assert [m.candidate.name for m in state["matches"]] == ["Local Two", "EarthSense", "Microsoft"]
    assert "Based in: ≈ Redmond, Washington · ⚠ outside your area" in state["markdown"]
    assert "Employees: ≈ 51-200 · in your range" in state["markdown"]


def test_companies_based_elsewhere_come_after_all_local_ones(tmp_path):
    locals_ = [bare(f"Local {n}", f"l{n}.example") for n in range(5)]
    estimates = {c.name: ("Champaign, Illinois", None, "in_area") for c in locals_}
    estimates["Microsoft"] = ("Redmond, Washington", "10,000+", "same_country")

    state = discover(
        tmp_path, [bare("Microsoft", "microsoft.example"), *locals_], estimates=estimates
    )

    # Show local companies first, then a headline where the list moves elsewhere.
    names = [m.candidate.name for m in state["matches"]]
    assert names[-1] == "Microsoft" and len(names) == 6
    assert "## Based outside Minnesota Twin Cities" in state["markdown"]
    assert state["markdown"].index("Local 0") < state["markdown"].index("## Based outside")


def test_a_stated_location_and_size_beat_the_estimates(tmp_path):
    sourced = Candidate(
        name="Northwind",
        website="nw.example",
        location="Urbana, IL",
        employees="150",
        source_ids=[1],
    )

    markdown = discover(
        tmp_path, [sourced], estimates={"Northwind": ("Chicago, Illinois", "1,000+", "in_area")}
    )["markdown"]

    assert "Based in: Urbana, IL [1]\n   - Employees: 150 [1] · in your range" in markdown
    assert "Chicago" not in markdown


def test_other_countries_rank_last_and_nothing_local_is_said_plainly(tmp_path):
    # The owner's "Digital Books · Urbana-Champaign" search: no local companies, and a
    # Budapest company sat between two US ones.
    state = discover(
        tmp_path,
        [
            bare("PublishDrive", "pd.example"),
            bare("Draft2Digital", "d2d.example"),
            bare("Smashwords", "sw.example"),
        ],
        estimates={
            "PublishDrive": ("Budapest, Hungary", "11-50", "other_country"),
            "Draft2Digital": ("Oklahoma City, Oklahoma", "51-200", "same_country"),
            "Smashwords": ("Los Gatos, California", "11-50", "same_country"),
        },
    )

    assert [m.candidate.name for m in state["matches"]] == [
        "Draft2Digital",
        "Smashwords",
        "PublishDrive",
    ]
    assert "Based in: ≈ Budapest, Hungary · ⚠ in another country" in (state["markdown"])
    assert (
        "**No B2B SaaS companies based in Minnesota Twin Cities were found in the sources. "
        "These are the closest matches from elsewhere.**" in state["markdown"]
    )


def test_no_notice_when_some_companies_are_local(tmp_path):
    state = discover(
        tmp_path,
        [bare("Local", "l.example"), bare("Far", "f.example")],
        estimates={"Local": (None, None, "in_area"), "Far": (None, None, "other_country")},
    )

    assert "closest matches from elsewhere" not in state["markdown"]


@pytest.mark.parametrize(
    "in_area, country, area_country, expected",
    [
        ("yes", "USA", "United States", "in_area"),
        ("no", "USA", "United States", "same_country"),  # 'USA' and 'United States' match
        ("no", "Hungary", "United States", "other_country"),
        ("no", None, "United States", "same_country"),  # unknown country: not called foreign
        ("unclear", "Hungary", "United States", "unclear"),
    ],
)
def test_code_decides_same_or_other_country(in_area, country, area_country, expected):
    # Regression: asked to judge this itself, the model called New Jersey "another
    # country" for an Urbana-Champaign search.
    found = CompanyEstimate(name="X", country=country, in_area=in_area)

    assert compare_area(found, area_country) == expected


def test_distance_is_computed_from_coordinates_and_shown(tmp_path):
    # Champaign to Chicago is about 126 miles.
    assert round(miles_between(40.1164, -88.2434, 41.8781, -87.6298)) == 126

    class WithCoordinates(FakeLLM):
        def structured(self, schema, system, user, step):
            answer = super().structured(schema, system, user, step)
            if schema.__name__ == "CompanyEstimates":
                answer.area_latitude, answer.area_longitude = 40.1164, -88.2434
                for company in answer.companies:
                    company.latitude, company.longitude = 41.8781, -87.6298
            return answer

    services, _ = fake_services(
        tmp_path,
        llm=WithCoordinates(
            discovery_candidates=[bare("Chi Co", "chi.example")],
            estimates={"Chi Co": ("Chicago, Illinois", "51-200", "same_country")},
        ),
    )
    state = run_discovery(CRITERIA, services)

    assert round(state["matches"][0].candidate.distance_miles) == 126
    assert "Based in: ≈ Chicago, Illinois · 126 mi away · ⚠ outside your area" in state["markdown"]
    assert distance_text(2) == "under 5 mi away"


def test_results_are_grouped_local_then_elsewhere_then_unconfirmed_websites(tmp_path):
    # Move companies whose website was blocked or didn't open to the bottom.
    state = discover(
        tmp_path,
        [
            bare("Blocked Local", "bl.example"),
            bare("Far", "far.example"),
            bare("Near", "n.example"),
        ],
        sites={"Blocked Local": "blocked"},
        estimates={
            "Blocked Local": (None, None, "in_area"),
            "Far": (None, None, "same_country"),
            "Near": (None, None, "in_area"),
        },
    )

    assert [m.candidate.name for m in state["matches"]] == ["Near", "Far", "Blocked Local"]
    markdown = state["markdown"]
    assert markdown.index("**Near**") < markdown.index("## Based outside Minnesota Twin Cities")
    assert markdown.index("**Far**") < markdown.index("## Couldn't confirm the website")
    assert markdown.index("## Couldn't confirm the website") < markdown.index("**Blocked Local**")


def test_discovery_sources_are_numbered_in_card_order(tmp_path):
    # Source numbers looked random; they now run [1], [2]… down the list.
    northwind = Candidate(name="Northwind", website="nw.example", employees="150", source_ids=[2])
    acme = Candidate(name="Acme", website="acme.example", employees="5,000", source_ids=[1, 2])

    markdown = discover(tmp_path, [acme, northwind])["markdown"]

    first, second = markdown.index("**Northwind**"), markdown.index("**Acme**")
    assert first < second  # Northwind is in range, so it comes first
    assert "Employees: 150 [1] · in your range" in markdown
    assert "Employees: 5,000 [1][2] · ⚠ outside your range" in markdown
    listed = markdown.split("## Sources")[1].strip().splitlines()
    assert [line[:3] for line in listed] == ["[1]", "[2]"]


@pytest.mark.parametrize("size", ["0", "under 0", "0-10"])
def test_a_size_below_one_person_is_refused(size):
    # Regression (property test): "0" became 0-0 employees and "under 0" became 1-0.
    with pytest.raises(InvalidInput, match="isn't a size"):
        clean_criteria("B2B SaaS", "Chicago", size)


def test_a_size_of_thousands_of_digits_gets_a_plain_message():
    with pytest.raises(InvalidInput, match="size"):
        clean_criteria("software", "Minnesota", "9" * 5000)
