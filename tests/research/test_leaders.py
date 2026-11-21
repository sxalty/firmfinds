"""When sources name different CEOs: who is current, who may be outdated, who never was."""

from types import SimpleNamespace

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


def test_the_ceo_with_far_fewer_sources_may_be_outdated():
    # Grammarly, 2026-11-01: its former CEO stood beside the current one with no sign of it.
    assert people_after(
        [
            ("Shishir Mehrotra, CEO of Grammarly", [1, 2, 3]),
            ("Rahul Roy-Chowdhury, CEO of Grammarly", [4]),
        ],
        GRAMMARLY_SOURCES,
        company="Grammarly",
    ) == [
        "Shishir Mehrotra, CEO of Grammarly",
        "Rahul Roy-Chowdhury, CEO of Grammarly (may be outdated)",
    ]


def test_a_line_with_no_name_is_no_one_to_compare():
    # Audit, 2026-11-20: a nameless CEO line beside another raised IndexError, and the
    # brief's last step failed the whole run.
    assert people_after(
        [(", CEO", [1]), ("Jane Roe, CEO of Acme", [2])],
        [source(1, "A page."), source(2, "said Jane Roe, CEO of Acme.")],
    ) == [", CEO", "Jane Roe, CEO of Acme"]


def test_an_interim_ceo_is_newer_than_a_plain_one():
    # Zalo's VNG: only the CEO title is marked, not the person's other titles.
    sources = [
        source(1, "Kelly Wong was appointed interim CEO of VNG after Le Hong Minh, CEO of VNG.")
    ]
    assert people_after(
        [
            ("Kelly Wong, Deputy CEO of VNG; Interim CEO of VNG", [1]),
            ("Le Hong Minh, Founder and Chairman; CEO at VNG", [1]),
        ],
        sources,
        company="Zalo",
    ) == [
        "Kelly Wong, Deputy CEO of VNG; Interim CEO of VNG",
        "Le Hong Minh, Founder and Chairman; CEO at VNG (may be outdated)",
    ]


def test_an_acting_ceo_is_newer_even_when_the_old_one_has_no_company_named():
    # Sinch: a leadership change happened, so the old CEO is outdated, not a customer.
    sources = [
        source(1, "Jonas Dahlberg\n\nActing CEO and CFO", official=True),
        source(2, "Laurinda Pang, Chief Executive Officer\nBrett Scorza", official=True),
    ]
    assert people_after(
        [
            ("Jonas Dahlberg, Acting CEO and CFO", [1]),
            ("Laurinda Pang, Chief Executive Officer", [2]),
        ],
        sources,
        company="Sinch",
    ) == [
        "Jonas Dahlberg, Acting CEO and CFO",
        "Laurinda Pang, Chief Executive Officer (may be outdated)",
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


def test_a_ceo_named_only_beside_a_quote_on_the_companys_site_is_left_out():
    # A customer quote on Notion's homepage was read as Notion's CEO (2026-11-05).
    assert people_after(
        [("Ivan Zhao, Co-founder & CEO", [2, 3]), ("Michael Truell, Co-founder & CEO", [1])],
        NOTION_SOURCES,
        company="Notion",
    ) == ["Ivan Zhao, Co-founder & CEO"]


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


def test_wikipedia_settles_it_when_sources_are_even():
    sources = [
        source(1, "Ann Lee, CEO of Acme."),
        source(2, "Bob Ray, CEO of Acme."),
        source(3, "Acme's CEO is Ann Lee.", url="https://en.wikipedia.org/wiki/Acme"),
    ]
    assert people_after([("Ann Lee, CEO", [1]), ("Bob Ray, CEO", [2])], sources) == [
        "Ann Lee, CEO",
        "Bob Ray, CEO (may be outdated)",
    ]


def test_a_former_ceo_in_wikipedia_doesnt_make_them_current():
    sources = [
        source(1, "Ann Lee, CEO of Acme."),
        source(2, "Bob Ray, CEO of Acme."),
        source(3, "Former CEO Ann Lee left Acme.", url="https://en.wikipedia.org/wiki/Acme"),
    ]
    assert people_after([("Ann Lee, CEO", [1]), ("Bob Ray, CEO", [2])], sources) == [
        "Ann Lee, CEO",
        "Bob Ray, CEO",
    ]


def test_with_nothing_to_go_on_no_one_is_marked():
    sources = [source(1, "Ann Lee, CEO of Acme."), source(2, "Bob Ray, CEO of Acme.")]
    people = [("Ann Lee, CEO", [1]), ("Bob Ray, CEO", [2])]
    assert people_after(people, sources) == ["Ann Lee, CEO", "Bob Ray, CEO"]


def test_ceos_of_other_companies_and_regions_are_not_a_conflict():
    # Nubank's Brazil CEO and General Catalyst's CEO in Grammarly's brief are all correct.
    sources = [source(i, "text") for i in (1, 2, 3, 4)]
    people = [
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
    assert people_after(people, sources) == [text for text, _ in people]


def test_a_person_is_not_compared_with_themselves():
    sources = [source(1, "Ann Lee, CEO of Acme.")]
    assert people_after([("Ann Lee, CEO; Chief Executive Officer", [1])], sources) == [
        "Ann Lee, CEO; Chief Executive Officer"
    ]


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


def test_a_title_ending_in_a_period_is_still_a_ceo_title():
    # Sinch's Laurinda Pang went unmarked because the writer ended her line with a period.
    sources = [source(1, "Jonas Dahlberg, Acting CEO."), source(2, "Laurinda Pang, CEO of Sinch.")]
    assert people_after(
        [
            ("Jonas Dahlberg, Acting CEO and CFO.", [1]),
            ("Laurinda Pang, Chief Executive Officer.", [2]),
        ],
        sources,
        company="Sinch",
    ) == [
        "Jonas Dahlberg, Acting CEO and CFO.",
        "Laurinda Pang, Chief Executive Officer (may be outdated)",
    ]


def test_the_mark_reaches_the_finished_brief():
    services = Services(
        search=FakeSearch(),
        llm=FakeLLM(),
        budget=Budget(),
        log=RunLog("Grammarly", echo=lambda _: None),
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


def test_the_companys_own_page_naming_its_ceo_is_not_outvoted_two_to_one():
    # A real CEO cited only on the company's site, against news naming someone else twice:
    # before 2026-11-07 the news won, two sources to one.
    people = [
        ("Jane Roe, CEO of Acme", [1]),
        ("John Doe, CEO of Acme", [2, 3]),
    ]
    sources = [
        source(1, "Meet Acme's CEO Jane Roe.", "https://acme.example/about", official=True),
        source(2, "said John Doe, CEO of Acme."),
        source(3, "John Doe, CEO of Acme, spoke."),
    ]
    assert people_after(people, sources) == [
        "Jane Roe, CEO of Acme",
        "John Doe, CEO of Acme",
    ]


def test_the_own_site_counts_only_twice_so_wide_news_coverage_still_wins():
    # An old press release on the site may name a former CEO.
    people = [
        ("Jane Roe, CEO of Acme", [1]),
        ("John Doe, CEO of Acme", [2, 3, 4, 5]),
    ]
    sources = [
        source(1, "said Jane Roe, CEO of Acme.", "https://acme.example/press", official=True),
        *(source(i, f"John Doe, CEO of Acme, said ({i}).") for i in (2, 3, 4, 5)),
    ]
    assert people_after(people, sources) == [
        "Jane Roe, CEO of Acme (may be outdated)",
        "John Doe, CEO of Acme",
    ]


def test_a_former_ceo_on_the_companys_own_site_counts_once():
    people = [
        ("Jane Roe, CEO of Acme", [1]),
        ("John Doe, CEO of Acme", [2, 3]),
    ]
    sources = [
        source(1, "Jane Roe, former CEO of Acme.", "https://acme.example/a", official=True),
        source(2, "said John Doe, CEO of Acme."),
        source(3, "John Doe, CEO of Acme, spoke."),
    ]
    assert people_after(people, sources) == [
        "Jane Roe, CEO of Acme (may be outdated)",
        "John Doe, CEO of Acme",
    ]
