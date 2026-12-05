"""When sources name different CEOs: who is current, who may be outdated, who never was."""

from types import SimpleNamespace

import pytest

from firmfinds.core.budget import Budget
from firmfinds.core.models import Brief, Bullet, Source
from firmfinds.core.run_log import RunLog
from firmfinds.research.graph import finalize
from firmfinds.research.leaders import review_ceos
from firmfinds.services import Services
from tests.fakes import FakeLLM, FakeSearch


def source(id: int, content: str, url: str = "https://news.example/a", official=False) -> Source:
    return Source(id=id, url=url, title="t", groups=["people"], content=content, official=official)


def brief_with(people: list[tuple[str, list[int]]], caveats=()) -> Brief:
    bullets = [Bullet(text=text, source_ids=ids) for text, ids in people]
    return Brief(
        tldr=[],
        financials=[],
        developments=[],
        deals=[],
        people=bullets,
        caveats=list(caveats),
    )


def people_after(people, sources, company="Acme", caveats=()) -> list[str]:
    reviewed = review_ceos(brief_with(people, caveats), company, sources)
    return [bullet.text for bullet in reviewed.people]


GRAMMARLY_SOURCES = [
    source(1, "said Shishir Mehrotra, CEO of Grammarly."),
    source(2, "Shishir Mehrotra, Grammarly CEO, said."),
    source(3, "Grammarly CEO Shishir Mehrotra spoke."),
    source(4, "said Rahul Roy-Chowdhury, CEO of Grammarly, in 2023."),
]


NOTION_SOURCES = [
    source(
        1,
        "important competitive advantage for us to stay small while doing a lot."
        "Michael TruellCo-founder & CEO\nNotion’s thoughtful design",
        url="https://www.notion.com",
        official=True,
    ),
    source(2, "Ivan Zhao, CEO of Notion, said."),
    source(3, "Notion CEO Ivan Zhao has not indicated plans."),
]


OTHER_CEOS = [
    ("David Velez, Founder; Chief Executive Officer", [1, 2, 3]),
    ("Livia Chanes, Chief Executive Officer Brazil; CEO Latam", [4]),
    ("Hemant Taneja, CEO of General Catalyst", [4]),
    ("Sam Roe, Co-CEO", [4]),
    ("Jo Poe, Deputy CEO", [4]),
    ("Al Fox, Former CEO", [4]),
    # From saved briefs: a customer's own company, regions, and the CEO's staff.
    ("TK Kong, CEO and Co-founder of Venue", [4]),
    ("Molly Liu, Chief Executive Officer, Starbucks China", [4]),
    ("Brady Brewer, Chief Executive Officer, Starbucks International", [4]),
    ("Aleeza Lawson, Chief of Staff & Chief Executive Officer, Office of", [4]),
    ("Brandon Cheung, Deputy Chief of Staff & Chief Executive Officer, Office of", [4]),
]
TWO_CEOS = [("Ann Lee, CEO", [1]), ("Bob Ray, CEO", [2])]
TWO_SOURCES = [source(1, "Ann Lee, CEO of Acme."), source(2, "Bob Ray, CEO of Acme.")]
WIKIPEDIA = "https://en.wikipedia.org/wiki/Acme"


@pytest.mark.parametrize(
    ("people", "sources", "company", "expected"),
    [
        # Grammarly: its former CEO stood beside the current one with no sign of it.
        pytest.param(
            [
                ("Shishir Mehrotra, CEO of Grammarly", [1, 2, 3]),
                ("Rahul Roy-Chowdhury, CEO of Grammarly", [4]),
            ],
            GRAMMARLY_SOURCES,
            "Grammarly",
            [
                "Shishir Mehrotra, CEO of Grammarly",
                "Rahul Roy-Chowdhury, CEO of Grammarly (may be outdated)",
            ],
            id="the_ceo_with_far_fewer_sources_may_be_outdated",
        ),
        # Regression: a nameless CEO line beside another raised IndexError, and the
        # brief's last step failed the whole run.
        pytest.param(
            [(", CEO", [1]), ("Jane Roe, CEO of Acme", [2])],
            [source(1, "A page."), source(2, "said Jane Roe, CEO of Acme.")],
            "Acme",
            [", CEO", "Jane Roe, CEO of Acme"],
            id="a_line_with_no_name_is_no_one_to_compare",
        ),
        # Zalo's VNG: only the CEO title is marked, not the person's other titles.
        pytest.param(
            [
                ("Kelly Wong, Deputy CEO of VNG; Interim CEO of VNG", [1]),
                ("Le Hong Minh, Founder and Chairman; CEO at VNG", [1]),
            ],
            [
                source(
                    1, "Kelly Wong was appointed interim CEO of VNG after Le Hong Minh, CEO of VNG."
                )
            ],
            "Zalo",
            [
                "Kelly Wong, Deputy CEO of VNG; Interim CEO of VNG",
                "Le Hong Minh, Founder and Chairman; CEO at VNG (may be outdated)",
            ],
            id="an_interim_ceo_is_newer_than_a_plain_one",
        ),
        # Sinch: a leadership change happened, so the old CEO is outdated, not a customer.
        pytest.param(
            [
                ("Jonas Dahlberg, Acting CEO and CFO", [1]),
                ("Laurinda Pang, Chief Executive Officer", [2]),
            ],
            [
                source(1, "Jonas Dahlberg\n\nActing CEO and CFO", official=True),
                source(2, "Laurinda Pang, Chief Executive Officer\nBrett Scorza", official=True),
            ],
            "Sinch",
            [
                "Jonas Dahlberg, Acting CEO and CFO",
                "Laurinda Pang, Chief Executive Officer (may be outdated)",
            ],
            id="an_acting_ceo_is_newer_even_when_the_old_one_has_no_company_named",
        ),
        # A customer quote on Notion's homepage was read as Notion's CEO.
        pytest.param(
            [("Ivan Zhao, Co-founder & CEO", [2, 3]), ("Michael Truell, Co-founder & CEO", [1])],
            NOTION_SOURCES,
            "Notion",
            ["Ivan Zhao, Co-founder & CEO"],
            id="a_ceo_named_only_beside_a_quote_on_the_companys_site_is_left_out",
        ),
        pytest.param(
            TWO_CEOS,
            [*TWO_SOURCES, source(3, "Acme's CEO is Ann Lee.", url=WIKIPEDIA)],
            "Acme",
            ["Ann Lee, CEO", "Bob Ray, CEO (may be outdated)"],
            id="wikipedia_settles_it_when_sources_are_even",
        ),
        pytest.param(
            TWO_CEOS,
            [*TWO_SOURCES, source(3, "Former CEO Ann Lee left Acme.", url=WIKIPEDIA)],
            "Acme",
            ["Ann Lee, CEO", "Bob Ray, CEO"],
            id="a_former_ceo_in_wikipedia_doesnt_make_them_current",
        ),
        pytest.param(
            TWO_CEOS,
            TWO_SOURCES,
            "Acme",
            ["Ann Lee, CEO", "Bob Ray, CEO"],
            id="with_nothing_to_go_on_no_one_is_marked",
        ),
        # Nubank's Brazil CEO and General Catalyst's CEO in Grammarly's brief are all correct.
        pytest.param(
            OTHER_CEOS,
            [source(i, "text") for i in (1, 2, 3, 4)],
            "Acme",
            [text for text, _ in OTHER_CEOS],
            id="ceos_of_other_companies_and_regions_are_not_a_conflict",
        ),
        pytest.param(
            [("Ann Lee, CEO; Chief Executive Officer", [1])],
            [source(1, "Ann Lee, CEO of Acme.")],
            "Acme",
            ["Ann Lee, CEO; Chief Executive Officer"],
            id="a_person_is_not_compared_with_themselves",
        ),
        # Sinch's Laurinda Pang went unmarked because the writer ended her line with a period.
        pytest.param(
            [
                ("Jonas Dahlberg, Acting CEO and CFO.", [1]),
                ("Laurinda Pang, Chief Executive Officer.", [2]),
            ],
            [source(1, "Jonas Dahlberg, Acting CEO."), source(2, "Laurinda Pang, CEO of Sinch.")],
            "Sinch",
            [
                "Jonas Dahlberg, Acting CEO and CFO.",
                "Laurinda Pang, Chief Executive Officer (may be outdated)",
            ],
            id="a_title_ending_in_a_period_is_still_a_ceo_title",
        ),
        # A real CEO cited only on the company's site, against news naming someone else twice:
        # without the double count, the news would win, two sources to one.
        pytest.param(
            [("Jane Roe, CEO of Acme", [1]), ("John Doe, CEO of Acme", [2, 3])],
            [
                source(1, "Meet Acme's CEO Jane Roe.", "https://acme.example/about", official=True),
                source(2, "said John Doe, CEO of Acme."),
                source(3, "John Doe, CEO of Acme, spoke."),
            ],
            "Acme",
            ["Jane Roe, CEO of Acme", "John Doe, CEO of Acme"],
            id="the_companys_own_page_naming_its_ceo_is_not_outvoted_two_to_one",
        ),
        # An old press release on the site may name a former CEO.
        pytest.param(
            [("Jane Roe, CEO of Acme", [1]), ("John Doe, CEO of Acme", [2, 3, 4, 5])],
            [
                source(
                    1, "said Jane Roe, CEO of Acme.", "https://acme.example/press", official=True
                ),
                *(source(i, f"John Doe, CEO of Acme, said ({i}).") for i in (2, 3, 4, 5)),
            ],
            "Acme",
            ["Jane Roe, CEO of Acme (may be outdated)", "John Doe, CEO of Acme"],
            id="the_own_site_counts_only_twice_so_wide_news_coverage_still_wins",
        ),
        pytest.param(
            [("Jane Roe, CEO of Acme", [1]), ("John Doe, CEO of Acme", [2, 3])],
            [
                source(1, "Jane Roe, former CEO of Acme.", "https://acme.example/a", official=True),
                source(2, "said John Doe, CEO of Acme."),
                source(3, "John Doe, CEO of Acme, spoke."),
            ],
            "Acme",
            ["Jane Roe, CEO of Acme (may be outdated)", "John Doe, CEO of Acme"],
            id="a_former_ceo_on_the_companys_own_site_counts_once",
        ),
    ],
)
def test_which_ceo_may_be_outdated(people, sources, company, expected):
    assert people_after(people, sources, company) == expected


def test_a_warning_about_a_customers_title_goes_too():
    warning = (
        "The identity of the CEO is conflicted: Notion's homepage attributes a quote to "
        "'Michael Truell, Co-founder & CEO', while other sources name Ivan Zhao."
    )
    other = "Revenue figures are third-party estimates."
    reviewed = review_ceos(
        brief_with([("Ivan Zhao, Co-founder & CEO", [2, 3])], [warning, other]),
        "Notion",
        NOTION_SOURCES,
    )
    assert reviewed.caveats == [other]


def test_a_real_ceo_conflict_warning_stays():
    warning = "Sources disagree on the CEO: Rahul Roy-Chowdhury or Shishir Mehrotra."
    reviewed = review_ceos(
        brief_with([("Shishir Mehrotra, CEO of Grammarly", [1, 2, 3])], [warning]),
        "Grammarly",
        GRAMMARLY_SOURCES,
    )
    assert reviewed.caveats == [warning]


def test_marking_twice_changes_nothing():
    first = review_ceos(
        brief_with(
            [
                ("Shishir Mehrotra, CEO of Grammarly", [1, 2, 3]),
                ("Rahul Roy-Chowdhury, CEO of Grammarly", [4]),
            ]
        ),
        "Grammarly",
        GRAMMARLY_SOURCES,
    )
    assert review_ceos(first, "Grammarly", GRAMMARLY_SOURCES).people == first.people


def test_the_original_brief_is_not_changed():
    brief = brief_with([("Ann Lee, CEO", [1]), ("Bob Ray, CEO", [1, 2, 3])])
    sources = [source(1, "Ann Lee, CEO of Acme, and Bob Ray"), source(2, "x"), source(3, "y")]
    review_ceos(brief, "Acme", sources)
    assert brief.people[0].text == "Ann Lee, CEO"


def test_the_mark_reaches_the_finished_brief():
    services = Services(
        search=FakeSearch(),
        llm=FakeLLM(),
        budget=Budget(),
        log=RunLog(),
    )
    state = {
        "company": "Grammarly",
        "website": "grammarly.com",
        "brief": brief_with(
            [
                ("Shishir Mehrotra, CEO of Grammarly", [1, 2, 3]),
                ("Rahul Roy-Chowdhury, CEO of Grammarly", [4]),
            ]
        ),
        "sources": GRAMMARLY_SOURCES,
    }
    result = finalize(state, SimpleNamespace(context=services))
    assert "Rahul Roy-Chowdhury, CEO of Grammarly (may be outdated)" in result["markdown"]
    assert "Shishir Mehrotra, CEO of Grammarly (may be outdated)" not in result["markdown"]
