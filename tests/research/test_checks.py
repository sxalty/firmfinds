from datetime import date

import pytest

from firmfinds.core.models import Brief, Bullet, Fact, Source
from firmfinds.research.checks import (
    check_brief,
    check_financial_summary,
    facts_with_strong_sources,
    lead_with_newest_revenue,
    missing_headlines,
    move_typed_citations,
    readable_date,
)

SOURCE = Source(
    id=1,
    url="https://acme.example",
    title="Acme",
    groups=["overview"],
    content="Acme launched Acme AI in May 2025. It bought Beta in March 2019 and acquired "
    "Beta, a data tool, on August 1, 2025. It launched Acme Agents on June 9, 2026, and "
    "acquired Gamma for $20 million in April 2025. Launched on 2026-06-09 with cash flow.",
)
FACT = Fact(section="financials", claim="Revenue was $10 million in 2025.", source_ids=[1])


def brief_with(**sections) -> Brief:
    empty = {name: [] for name in ("tldr", "financials", "developments", "deals", "people")}
    return Brief(**(empty | sections))


def test_reported_label_is_removed_outside_financials():
    # Regression: the writer labeled Recent developments bullets "Reported".
    brief = brief_with(
        developments=[Bullet(text="May 2025: Launched Acme AI.", source_ids=[1], tag="reported")],
        financials=[Bullet(text="Revenue: $10 million (2025).", source_ids=[1], tag="reported")],
    )

    cleaned, removed = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.developments[0].tag == ""
    assert cleaned.financials[0].tag == "reported"
    assert removed == []


def test_outdated_and_conflicting_labels_are_kept_anywhere():
    brief = brief_with(
        deals=[Bullet(text="March 2019: Bought Beta.", source_ids=[1], tag="outdated")]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.deals[0].tag == "outdated"


# ----- Contact details -----

CONTACT_PAGE = Source(
    id=5,
    url="https://acme.example/contact",
    title="Contact",
    groups=["people"],
    content="Jane Doe, CEO: jane.doe@acme.example. Partnerships: partners@acme.example. "
    + "x" * 400
    + " Press: media@acme.example",
)
PROFILE = Source(
    id=9,
    url="https://www.linkedin.com/in/janedoe",
    title="Jane Doe - CEO - Acme | LinkedIn",
    groups=["people"],
    content="Jane Doe. CEO at Acme.",
)


def test_writer_text_with_an_email_or_phone_is_removed_but_figures_and_dates_are_not():
    brief = brief_with(
        people=[
            Bullet(text="Jane Doe, CEO, jane@acme.example", source_ids=[1]),
            Bullet(text="Sam Roe, CTO, +1 (212) 555-0147", source_ids=[1]),
        ],
        developments=[
            Bullet(text="Launched on 2026-06-09 with $1,050 million in cash flow.", source_ids=[1])
        ],
    )

    cash_flow = Fact(section="developments", claim="$1,050 million in cash flow.", source_ids=[1])

    cleaned, removed = check_brief(brief, [FACT, cash_flow], [SOURCE])

    assert cleaned.people == []
    assert len(cleaned.developments) == 1
    assert removed == ["people: a bullet containing an email or phone number"] * 2


def test_the_same_person_is_listed_once_with_all_titles_and_sources():
    # Regression (the Zalo brief): two facts about one founder became two People lines.
    brief = brief_with(
        people=[
            Bullet(text="Vương Quang Khải, executive Vice President of VNG", source_ids=[7]),
            Bullet(text="Vương Quang Khải, title not found in sources", source_ids=[1, 7]),
            Bullet(text="Jane Doe, CEO", source_ids=[1]),
            Bullet(text="Jane Doe, Co-founder", source_ids=[1]),
            Bullet(text="Sam Roe, title not found in sources", source_ids=[1]),
        ]
    )
    sources = [SOURCE, Source(id=7, url="https://vng.example", title="VNG", groups=["people"])]

    cleaned, _ = check_brief(brief, [FACT], sources)

    assert [(b.text, b.source_ids) for b in cleaned.people] == [
        ("Vương Quang Khải, executive Vice President of VNG", [1, 7]),
        ("Jane Doe, CEO; Co-founder", [1]),
    ]


def test_people_without_a_real_title_are_left_out():
    # Regression (Datadog brief): the brief called Adam Blitzer "leadership". No
    # blank lines in People to know; show a title or leave the person out.
    brief = brief_with(
        people=[
            Bullet(text="Adam Blitzer, leadership", source_ids=[1]),
            Bullet(text="Jane Doe, Head of Leadership Development", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == ["Jane Doe, Head of Leadership Development"]


def test_a_people_line_with_no_name_is_left_out():
    # Audit, 2026-11-20: ", CEO" beside another CEO line made the CEO review fail the whole
    # run, after its search credits were spent.
    brief = brief_with(
        people=[
            Bullet(text=", CEO", source_ids=[1]),
            Bullet(text="Jane Doe, CEO", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == ["Jane Doe, CEO"]


def test_developments_and_deals_without_a_year_are_left_out():
    # Undated deals read as generated rather than informative.
    brief = brief_with(
        developments=[
            Bullet(text="Launched Acme AI.", source_ids=[1]),
            Bullet(text="June 9, 2026: Launched Acme Agents.", source_ids=[1]),
        ],
        deals=[
            Bullet(text="Acquired Beta, a data tool.", source_ids=[1]),
            Bullet(text="April 2025: Acquired Gamma for $20 million.", source_ids=[1]),
        ],
    )

    cleaned, removed = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.developments] == ["June 9, 2026: Launched Acme Agents."]
    assert [b.text for b in cleaned.deals] == ["April 2025: Acquired Gamma for $20 million."]
    assert removed == []


def test_titles_in_capitals_are_shown_in_normal_case():
    brief = brief_with(
        people=[
            Bullet(text="David Obstler, CHIEF FINANCIAL OFFICER", source_ids=[1]),
            Bullet(text="Olivier Pomel, CEO & CO-FOUNDER", source_ids=[1]),
            Bullet(text="Jane Doe, EVP, Operations", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == [
        "David Obstler, Chief Financial Officer",
        "Olivier Pomel, CEO & Co-Founder",
        "Jane Doe, EVP, Operations",
    ]


def test_source_numbers_typed_into_the_text_become_citations():
    # Regression (Telkom Indonesia brief): "[10]" in the text looked like a figure no fact
    # supports, so four true financial results were removed.
    fact = Fact(section="financials", claim="2024 revenue was Rp149,967 billion.", source_ids=[1])
    brief = brief_with(
        financials=[Bullet(text="2024 revenue was Rp149,967 billion [1].", tag="reported")],
        tldr=[Bullet(text="Telkom sells broadband [1, 7].", source_ids=[])],
    )
    sources = [SOURCE, Source(id=7, url="https://b.example", title="B", groups=["overview"])]

    cleaned, removed = check_brief(brief, [fact], sources)

    assert [(b.text, b.source_ids) for b in cleaned.financials] == [
        ("2024 revenue was Rp149,967 billion.", [1])
    ]
    assert cleaned.tldr[0].source_ids == [1, 7]
    assert removed == []


def test_numeric_dates_are_written_in_words():
    # Regression (VNG, Lightspeed briefs): "2025-08-01: …" next to "April 23, 2025: …".
    brief = brief_with(deals=[Bullet(text="2025-08-01: Acquired Beta.", source_ids=[1])])

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.deals[0].text == "August 1, 2025: Acquired Beta."


def test_titles_are_tidied_without_breaking_acronyms_and_vague_ones_are_left_out():
    brief = brief_with(
        people=[
            Bullet(text="Le Hong Minh, chairman and chief executive officer", source_ids=[1]),
            Bullet(text="Jonathan Bean, Executive Vice President, EMEA", source_ids=[1]),
            Bullet(text="Nguyen Le Thanh, key person at VNG Corporation", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == [
        "Le Hong Minh, Chairman and Chief Executive Officer",
        "Jonathan Bean, Executive Vice President, EMEA",
    ]


def test_a_dated_item_whose_year_is_not_in_its_source_is_left_out():
    # Regression (VNG brief): the source said "reported by Nikkei Asia on May 15" with no
    # year; the brief said "May 15, 2026" in one run and 2025 in another.
    article = Source(
        id=5,
        url="https://news.example/vng",
        title="VNG news",
        groups=["news_deals"],
        published_date="Mon, 08 Jun 2026 02:00:51 GMT",
        content="VNG partners with Nvidia, according to a report by Nikkei Asia on May 15. "
        "Shareholders met at the annual meeting.",
    )
    brief = brief_with(
        deals=[Bullet(text="May 15, 2026: VNG partnered with Nvidia.", source_ids=[5])],
        developments=[
            # Dated with the article's own date, or a few days before it: kept.
            Bullet(text="June 8, 2026: Shareholders met.", source_ids=[5]),
            Bullet(text="2026-06-05: Shareholders met.", source_ids=[5]),
        ],
    )

    cleaned, _ = check_brief(brief, [FACT], [article])

    assert cleaned.deals == []
    assert [b.text for b in cleaned.developments] == [
        "June 8, 2026: Shareholders met.",
        "June 5, 2026: Shareholders met.",
    ]


@pytest.mark.parametrize(
    "written, shown",
    [
        ("2025-08-01: Acquired Beta.", "August 1, 2025: Acquired Beta."),
        ("15/09/2026: Acquired Beta.", "September 15, 2026: Acquired Beta."),
        ("12-12-2025: Acquired Beta.", "December 12, 2025: Acquired Beta."),
        ("05/06/2026: Acquired Beta.", "05/06/2026: Acquired Beta."),  # May 6 or June 5?
    ],
)
def test_numeric_dates_become_words_unless_they_read_both_ways(written, shown):
    assert readable_date(written) == shown


def test_the_same_person_in_different_capitals_is_listed_once():
    # Found by a fake-bug run: "JANE DOE" and "Jane Doe" weren't tested together.
    brief = brief_with(
        people=[
            Bullet(text="JANE DOE, CEO", source_ids=[1]),
            Bullet(text="Jane Doe, Co-founder", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == ["JANE DOE, CEO; Co-founder"]


def test_a_date_written_with_leading_zeros_supports_the_same_date_in_words():
    # Regression (Rappi brief): the fact said 2025-09-08; "September 8" was removed as an
    # unsupported number.
    fact = Fact(
        section="financials",
        claim="Rappi raised a $25M Series F.",
        source_ids=[1],
        date="2025-09-08",
    )
    brief = brief_with(
        financials=[
            Bullet(
                text="Rappi raised a $25M Series F on September 8, 2025.",
                source_ids=[1],
                tag="reported",
            )
        ]
    )

    cleaned, removed = check_brief(brief, [fact], [SOURCE])

    assert removed == []
    assert len(cleaned.financials) == 1


def test_a_title_contained_in_another_is_not_repeated():
    # Regression (Rappi brief): "Simón Borrero, CEO and Co-Founder; Co-Founder".
    brief = brief_with(
        people=[
            Bullet(text="Simón Borrero, CEO and Co-Founder", source_ids=[1]),
            Bullet(text="Simón Borrero, Co-Founder", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert [b.text for b in cleaned.people] == ["Simón Borrero, CEO and Co-Founder"]


def test_developments_and_deals_are_listed_newest_first():
    # Regression (Foodics brief): June 2026 was listed before August 2026.
    src = Source(
        id=1,
        url="https://acme.example",
        title="Acme",
        groups=["news_deals"],
        content="June 22, 2026 Acme bought Norma. August 24, 2026 Acme renewed B.Laban. "
        "In 2019 Acme partnered with L'Oréal. July 2018 Acme acquired Lavito.",
    )
    brief = brief_with(
        deals=[
            Bullet(text="June 22, 2026: Acme bought Norma.", source_ids=[1]),
            Bullet(text="2019: Acme partnered with L'Oréal.", source_ids=[1]),
            Bullet(text="August 24, 2026: Acme renewed its B.Laban partnership.", source_ids=[1]),
            Bullet(text="July 2018: Acme acquired Lavito.", source_ids=[1]),
        ]
    )

    cleaned, _ = check_brief(brief, [FACT], [src])

    assert [b.text.split(":")[0] for b in cleaned.deals] == [
        "August 24, 2026",
        "June 22, 2026",
        "2019",
        "July 2018",
    ]


def test_a_one_word_title_in_capitals_is_an_acronym_and_kept():
    # Regression (Booksy brief): "CPCO" became "Cpco".
    brief = brief_with(people=[Bullet(text="Greg Sheppard, CPCO", source_ids=[1])])

    cleaned, _ = check_brief(brief, [FACT], [SOURCE])

    assert cleaned.people[0].text == "Greg Sheppard, CPCO"


# ----- Aimed at mutants that survived mutation testing -----


def test_checking_never_changes_the_writers_original_brief():
    original = brief_with(
        developments=[Bullet(text="2025-08-01: Acme opened.", source_ids=[1, 99])]
    )
    before = original.model_copy(deep=True)

    check_brief(original, [], [SOURCE])

    assert original == before


def test_caveats_lose_typed_numbers():
    brief = brief_with()
    brief.caveats = ["Sources disagree on revenue [3]."]

    cleaned, _ = check_brief(brief, [], [SOURCE])

    assert cleaned.caveats == ["Sources disagree on revenue."]


def test_a_typed_citation_is_added_to_the_sources_already_cited():
    brief = brief_with(tldr=[Bullet(text="Acme sells software [2].", source_ids=[1])])
    second = SOURCE.model_copy(update={"id": 2, "url": "https://acme.example/2"})

    cleaned, _ = check_brief(brief, [], [SOURCE, second])

    assert cleaned.tldr[0].source_ids == [1, 2]


def test_a_lines_own_sources_typed_in_round_brackets_are_removed():
    """A Figma sheet, 2026-11-19: "…from idea to ship (5, 9)." beside its links [1][2]."""
    brief = brief_with(
        tldr=[
            Bullet(
                text="Figma runs a design platform from idea to ship (5, 9).", source_ids=[5, 9]
            ),
            Bullet(text="Customers pick from four seat types (16) on each plan.", source_ids=[16]),
        ]
    )
    sources = [
        SOURCE.model_copy(update={"id": n, "url": f"https://a.example/{n}"}) for n in (5, 9, 16)
    ]

    cleaned, _ = check_brief(brief, [], sources)

    assert [b.text for b in cleaned.tldr] == [
        "Figma runs a design platform from idea to ship.",
        "Customers pick from four seat types on each plan.",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Acme has 603 customers above $1M ARR (603).",  # a count, not its sources
        "Acme employs about 8,100 people (8,100).",
        "Acme's Data Engineer Intern (2027) role opened in May.",
        "Acme reported an operating loss of $(44) million.",
        "Acme cites sources 1 and 7 (1, 7).",  # 7 is not one of this line's sources
    ],
)
def test_numbers_in_brackets_that_are_not_the_lines_sources_stay(text):
    bullet = Bullet(text=text, source_ids=[1])

    move_typed_citations(bullet)

    assert bullet.text == text


def test_a_missing_source_does_not_stop_the_date_check_on_the_next_one():
    brief = brief_with(
        developments=[Bullet(text="May 2025: Acme launched Acme AI.", source_ids=[99, 1])]
    )

    cleaned, _ = check_brief(brief, [], [SOURCE])

    assert len(cleaned.developments) == 1


def test_items_in_the_same_year_are_sorted_by_month_then_day():
    brief = brief_with(
        developments=[
            Bullet(text="2025: Acme grew.", source_ids=[1]),
            Bullet(text="March 2025: Acme hired a CFO.", source_ids=[1]),
            Bullet(text="Aug 1, 2025: Acme bought Beta.", source_ids=[1]),
            Bullet(text="August 20, 2025: Acme opened in Austin.", source_ids=[1]),
        ]
    )
    source = SOURCE.model_copy(
        update={"content": "In March 2025, on Aug 1, 2025, on August 20, 2025, all in 2025."}
    )

    cleaned, _ = check_brief(brief, [], [source])

    assert [b.text.split(":")[0] for b in cleaned.developments] == [
        "August 20, 2025",
        "Aug 1, 2025",
        "March 2025",
        "2025",
    ]


def test_the_31st_of_a_month_is_a_day_not_a_year():
    assert readable_date("31/12/2025: Acme closed its books.").startswith("December 31, 2025")


def test_two_word_titles_in_capitals_are_put_in_normal_case():
    from firmfinds.research.checks import tidy_title

    assert tidy_title("CHIEF OFFICER") == "Chief Officer"


def test_the_date_check_skips_an_unknown_source_and_reads_the_next():
    from firmfinds.research.checks import year_in_sources

    bullet = Bullet(text="May 2025: Acme launched Acme AI.", source_ids=[99, 1])

    assert year_in_sources(bullet, {1: SOURCE})


FIGURES = [
    Bullet(text="Revenue: $3.43 billion in fiscal 2025, up 28% year over year.", tag="reported"),
    Bullet(text="Free cash flow: $279 million in Q2 2026.", tag="reported"),
    Bullet(text="Valuation: not found in the sources checked", tag="unavailable"),
]


def test_the_financial_summary_stays_when_it_uses_only_figures_shown():
    brief = brief_with(
        financials=FIGURES,
        financial_summary="Growing 28% with positive cash flow: likely has budget.",
    )

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == brief.financial_summary and note is None


def test_a_financial_summary_with_a_figure_not_shown_is_removed_and_explained():
    # The summary is the AI's reading of the figures, so it may not bring its own.
    brief = brief_with(financials=FIGURES, financial_summary="Growing 35% a year: has budget.")

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == ""
    assert note and "35" in note


@pytest.mark.parametrize(
    "summary, kept",
    [
        ("Growing over 40% a year: likely still hiring.", True),  # 43% shown (Figma)
        ("Growing nearly 45% a year: likely still hiring.", True),
        ("Growing over 30% a year: likely still hiring.", False),  # too far below 43%
        ("Growing over 50% a year: likely still hiring.", False),  # above every figure
        ("Growing about 42% a year: likely still hiring.", False),  # not a round number
    ],
)
def test_a_hedged_round_percentage_near_a_shown_one_keeps_the_summary(summary, kept):
    """Three of four sheets lost "What this means" to "over 40%" for 43% (2026-11-19)."""
    figures = [
        Bullet(text="Revenue: $391.4 million in Q3 2026, up 43%.", source_ids=[1]),
        Bullet(text="Free cash flow: $41.5 million in Q3 2026.", source_ids=[1]),
    ]
    brief = brief_with(financials=figures, financial_summary=summary)

    checked, _ = check_financial_summary(brief)

    assert (checked.financial_summary == summary) == kept


def test_no_financial_summary_from_a_single_figure():
    brief = brief_with(financials=FIGURES[:1], financial_summary="Growing 28%: likely has budget.")

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == "" and note is None


def test_headline_figures_the_writer_left_out_are_named_for_the_run_log():
    # Regression (3 tuned RAG briefs): free cash flow was found every time, shown never.
    facts = [
        Fact(section="financials", claim="Q2 2026 revenue was $1.12 billion.", source_ids=[1]),
        Fact(section="financials", claim="Free cash flow was $279 million.", source_ids=[1]),
    ]
    brief = brief_with(
        financials=[Bullet(text="Revenue: $1.12 billion in Q2 2026.", tag="reported")]
    )

    assert missing_headlines(facts, brief) == ["free cash flow"]


def test_a_label_typed_into_a_financial_bullet_is_removed():
    # Runs 3 and 6 (2026-10-28): "(reported)" and "Tag: 'reported'" next to the label.
    fact = Fact(section="financials", claim="Q2 2026 revenue was $1.12 billion.", source_ids=[1])
    text = "Revenue: $1.12 billion in Q2 2026."
    typed = [
        Bullet(text=f"{text} (reported)", source_ids=[1], tag="reported"),
        Bullet(text=f"{text} Tag: 'reported'", source_ids=[1], tag="reported"),
        Bullet(text=f"{text} reported", source_ids=[1], tag="reported"),
    ]

    cleaned, _ = check_brief(brief_with(financials=typed), [fact], [SOURCE])

    assert [b.text for b in cleaned.financials] == [text, text, text]


def test_an_older_quarter_shown_instead_of_the_newest_is_named_for_the_run_log():
    # Datadog (2026-10-28): the facts had Q2 2026, the brief showed Q4 2025.
    facts = [
        Fact(section="financials", claim="Q2 2026 revenue was $1.12 billion.", source_ids=[1]),
        Fact(section="financials", claim="Q4 2025 revenue was $953 million.", source_ids=[1]),
    ]
    brief = brief_with(
        financials=[Bullet(text="Revenue: $953 million in Q4 2025.", tag="reported")]
    )

    assert missing_headlines(facts, brief) == ["latest quarter (Q2 2026)"]


def test_a_summary_figure_matches_the_same_figure_written_with_a_trailing_zero():
    # Regression (Datadog, 2026-10-28): "$5 billion in cash" was removed because the
    # section showed "$5.0 billion".
    shown = [
        Bullet(text="Revenue: $1.12 billion in Q2 2026, up 36%.", tag="reported"),
        Bullet(text="Cash: cash and equivalents were $5.0 billion.", tag="reported"),
    ]
    brief = brief_with(financials=shown, financial_summary="Growing 36% with $5 billion in cash.")

    kept, note = check_financial_summary(brief)

    assert kept.financial_summary == brief.financial_summary and note is None


def test_cash_written_with_a_comma_counts_as_shown():
    facts = [
        Fact(
            section="financials",
            claim="Cash and cash equivalents were $5.0 billion.",
            source_ids=[1],
        )
    ]
    brief = brief_with(
        financials=[
            Bullet(
                text="Cash: Cash, cash equivalents, and securities: $5.0 billion.", tag="reported"
            )
        ]
    )

    assert missing_headlines(facts, brief) == []


# ----- The same amount written in another unit (Datadog, 2026-11-05) -----


def financials_after_check(claim: str, text: str) -> list[str]:
    """The financial bullets left when a fact says `claim` and the writer wrote `text`."""
    fact = Fact(section="financials", claim=claim, source_ids=[1])
    brief = brief_with(financials=[Bullet(text=text, source_ids=[1], tag="reported")])
    cleaned, _ = check_brief(brief, [fact], [SOURCE])
    return [bullet.text for bullet in cleaned.financials]


@pytest.mark.parametrize(
    ("claim", "text"),
    [
        # The real case: Datadog's revenue showed as "not found" though a source had it.
        ("Q3 2026 revenue was $1.20 billion.", "Revenue: Q3 2026 was $1,200 million."),
        ("Revenue was $1,200 million.", "Revenue: $1.2 billion."),
        ("Revenue was $1.2B.", "Revenue: $1,200M."),
        ("Net sales were SEK 27,080m.", "Revenue: SEK 27.08 billion."),
        ("Revenue was 13 trillion VND.", "Revenue: 13,000 billion VND."),
        # The unit is said once for a range.
        ("Guidance is $1.19 to $1.20 billion.", "Outlook: $1.19 billion."),
        ("Guidance is $1.19-$1.20 billion.", "Outlook: $1,190 million."),
        # How filings write a loss, and a currency between the number and its unit.
        ("Operating loss was $(44) million.", "Profitability: operating loss of $44 million."),
        ("A loss of (286) VND Bn in 2024.", "Profitability: a loss of VND 286B in 2024."),
        # A year just before an amount isn't part of it (Ramp, Notion).
        (
            "ARR passed $1.5 billion by June 2026 and $2 billion later.",
            "Revenue: $1.5 billion by June 2026 and $2 billion later.",
        ),
        (
            "ARR was $250 million in 2023 to $600 million.",
            "Revenue: $250 million in 2023 to $600 million.",
        ),
        # Written out in full, with no unit at all.
        ("Revenue was $1,200,000,000.", "Revenue: $1.2 billion."),
    ],
)
def test_an_amount_in_another_unit_is_the_same_figure(claim, text):
    assert financials_after_check(claim, text) == [text]


@pytest.mark.parametrize(
    ("claim", "text"),
    [
        # A different amount, even if close: the writer may not invent or round figures.
        ("Revenue was $1.20 billion.", "Revenue: $1,300 million."),
        ("Revenue was $3.43 billion.", "Revenue: $3,427.2 million."),
        ("Revenue was $1.20 billion.", "Revenue: $1,200 billion."),
        # The right digits in the wrong unit: 1,000 times off (2026-11-05).
        ("Revenue was $1.20 billion.", "Revenue: $1.20 million."),
        ("Revenue was $500 million.", "Revenue: $500 billion."),
        ("Revenue was $1,200 million.", "Revenue: $1,200 billion."),
        ("Guidance is $1.19 to $1.20 billion.", "Outlook: $1.19 million."),
        # A number elsewhere in the fact isn't the amount.
        ("Q3 revenue was $1.20 billion.", "Revenue: $3 billion."),
        # The digits of a converted amount don't support a number that isn't an amount.
        ("Revenue was $1.20 billion.", "Key metric: 1,200 customers."),
    ],
)
def test_a_different_amount_is_still_removed(claim, text):
    assert financials_after_check(claim, text) == []


@pytest.mark.parametrize(
    ("claim", "text", "shown"),
    [
        ("Revenue was $3,427.2 million.", "Revenue: $3.4 billion.", "Revenue: $3,427.2 million."),
        # The percentage elsewhere in the fact doesn't count; the amount does (Datadog).
        (
            "Market cap was $97.47B, revenue up 97%.",
            "Market cap: $97 billion.",
            "Market cap: $97.47B.",
        ),
    ],
)
def test_a_rounded_amount_is_shown_exactly_as_its_source_states_it(claim, text, shown):
    assert financials_after_check(claim, text) == [shown]


def test_the_summary_may_write_a_shown_amount_in_another_unit():
    bullets = [
        Bullet(text="Revenue: $1,200 million.", source_ids=[1], tag="reported"),
        Bullet(text="Cash: $5,200 million.", source_ids=[1], tag="reported"),
    ]
    summary = "With $5.2 billion in cash: likely has budget."
    brief = brief_with(financials=bullets).model_copy(update={"financial_summary": summary})
    assert check_financial_summary(brief)[0].financial_summary == summary
    invented = brief.model_copy(update={"financial_summary": "With $5.3 billion in cash."})
    assert check_financial_summary(invented)[0].financial_summary == ""


def test_the_summary_may_not_change_a_shown_amounts_unit():
    bullets = [
        Bullet(text="Revenue: $1.2 billion.", source_ids=[1], tag="reported"),
        Bullet(text="Cash: $5.2 billion.", source_ids=[1], tag="reported"),
    ]
    summary = "With $5.2 million in cash: careful with budgets."
    brief = brief_with(financials=bullets).model_copy(update={"financial_summary": summary})
    assert check_financial_summary(brief)[0].financial_summary == ""


def test_b2b_is_not_an_amount():
    assert financials_after_check("B2B revenue was $5 million.", "Revenue: B2B was $5 million.")


# ----- The newest revenue figure -----

TODAY = date(2026, 11, 5)
OLD_LINE = "Revenue: about $600 million ARR as of December 2025."


def revenue_fact(claim: str, when: str | None = "2026-07", kind="estimate") -> Fact:
    return Fact(section="financials", claim=claim, source_ids=[6], date=when, kind=kind)


def revenue_line(facts: list[Fact], line: str = OLD_LINE, tag="estimate") -> Bullet:
    brief = brief_with(financials=[Bullet(text=line, source_ids=[5], tag=tag)])
    return lead_with_newest_revenue(brief, facts, "Notion", TODAY).financials[0]


def test_the_newest_revenue_figure_leads_when_the_writer_left_it_out():
    sacra = "Sacra estimates Notion reached about $865 million in ARR in July 2026."

    line = revenue_line([revenue_fact(sacra)])

    assert line.text == f"Revenue: {sacra} Earlier: about $600 million ARR as of December 2025."
    assert line.source_ids == [5, 6]
    assert line.tag == "estimate"


def test_a_revenue_line_already_as_new_as_the_facts_stays_as_written():
    current = "Revenue: about $865 million ARR in July 2026, estimated by Sacra."
    fact = revenue_fact("Sacra estimates Notion reached about $865 million in ARR in July 2026.")

    assert revenue_line([fact], current).text == current


@pytest.mark.parametrize(
    "claim, when",
    [  # Each of these was added to a real saved brief by a looser version of this check.
        ("Notion guided to Q4 2026 revenue of $1.19 billion.", "2026-11-04"),
        ("Notion is targeting $900 million in revenue by the end of 2026.", "2026-07"),
        ("In its 2019 IPO filing Notion reported 2018 revenue of $198 million.", "2026-07"),
        ("As of October 8, 2026, Notion had a market cap of $98B and revenue of $3.97B.", None),
        ("Notion has raised $343M; annual revenue is estimated at $1B - $10B.", "2026-10"),
        ("Notion's unearned revenue and deposits were $594,205 at June 30, 2026.", None),
        ("Notion's enterprise ARR reached $500 million in July 2026.", "2026-07"),
        ("About half of Notion's $600M ARR came from AI in July 2026.", "2026-07"),
        ("Rival Acme reached $865 million in ARR in July 2026.", "2026-07"),  # another company
        ("Notion's revenue will reach $2 billion in December 2026.", "2026-12"),  # future
        ("Notion's revenue was large in July 2026.", "2026-07"),  # no amount
        ("Notion's revenue was $865 million.", None),  # no month
    ],
)
def test_figures_that_arent_the_whole_companys_latest_revenue_are_left_out(claim, when):
    assert revenue_line([revenue_fact(claim, when)]).text == OLD_LINE


@pytest.mark.parametrize("newer", ["Q2'26", "Q2 2026", "Q2/2026", "Q2 FY26", "2Q26", "June 2026"])
def test_a_newer_period_however_its_written_isnt_called_earlier(newer):
    # Nubank's "Q2'26" wasn't read as a date, so Q1 led and Q2 showed as "Earlier".
    fact = revenue_fact("Notion's revenue surpassed $5 billion in Q1 2026.", None, "reported")
    line = f"Revenue: $5.9 billion for {newer}."

    assert revenue_line([fact], line, "reported").text == line


def test_a_missing_revenue_line_isnt_filled_in():
    fact = revenue_fact("Sacra estimates Notion reached about $865 million in ARR in July 2026.")

    line = revenue_line([fact], "Revenue: not found in the sources checked", "unavailable")

    assert line.source_ids == [5] and "865" not in line.text


# ----- Financial lines rest on reports, not videos or social posts -----


def web_source(source_id: int, url: str) -> Source:
    return Source(id=source_id, url=url, title="Page", groups=["financials"], content="$5 million")


VIDEO = "https://www.youtube.com/watch?v=abc"
REPORT = "https://investors.acme.example/results"


def test_a_financial_line_cited_only_to_a_video_is_removed_with_a_note():
    brief = brief_with(financials=[Bullet(text="Market cap: $5 million.", source_ids=[1])])
    facts = [Fact(section="financials", claim="Market cap $5 million", source_ids=[1])]

    cleaned, removed = check_brief(brief, facts, [web_source(1, VIDEO)])

    assert cleaned.financials == []
    assert "video or social post" in removed[0]


def test_a_financial_line_with_a_report_too_keeps_only_the_report():
    brief = brief_with(financials=[Bullet(text="Revenue: $5 million.", source_ids=[1, 2])])
    facts = [Fact(section="financials", claim="Revenue $5 million", source_ids=[1, 2])]
    sources = [web_source(1, VIDEO), web_source(2, REPORT)]

    cleaned, removed = check_brief(brief, facts, sources)

    assert cleaned.financials[0].source_ids == [2]
    assert removed == []


def test_other_sections_may_still_cite_a_video():
    brief = brief_with(tldr=[Bullet(text="Acme sells software.", source_ids=[1])])
    facts = [Fact(section="tldr", claim="Acme sells software", source_ids=[1])]

    cleaned, _ = check_brief(brief, facts, [web_source(1, VIDEO)])

    assert cleaned.tldr[0].source_ids == [1]


def test_the_newest_revenue_never_comes_from_a_video():
    claim = "Notion reached about $865 million in ARR in July 2026."
    resting_on_video = Fact(section="financials", claim=claim, source_ids=[1], date="2026-07")
    both = Fact(section="financials", claim=claim, source_ids=[1, 2], date="2026-07")
    sources = [web_source(1, VIDEO), web_source(2, REPORT)]

    assert facts_with_strong_sources([resting_on_video], sources) == []
    assert facts_with_strong_sources([both], sources)[0].source_ids == [2]


# ----- A month or day the source doesn't state -----


def dated_line(text: str, content: str, url="https://press.example/a", published=None) -> str:
    source = Source(
        id=1,
        url=url,
        title="Page",
        groups=["news_deals"],
        content=content,
        published_date=published,
    )
    brief = brief_with(developments=[Bullet(text=text, source_ids=[1])])
    facts = [Fact(section="developments", claim=text, source_ids=[1])]
    return check_brief(brief, facts, [source])[0].developments[0].text


ACQUIRED = "Acme acquired Beta, a data tool."


def test_a_month_the_source_doesnt_state_is_cut_back_to_the_year():
    # Today's month, or one known from memory, on a page that only gives the year.
    line = dated_line(f"October 2026: {ACQUIRED}", f"In 2026, {ACQUIRED}")

    assert line == f"2026: {ACQUIRED}"


def test_a_day_the_source_doesnt_state_is_cut_back_to_the_month():
    line = dated_line(f"March 24, 2026: {ACQUIRED}", f"In March 2026, {ACQUIRED}")

    assert line == f"March 2026: {ACQUIRED}"


@pytest.mark.parametrize(
    "written, stated",
    [
        ("October 2026", "On October 8, 2026, Acme acquired Beta, a data tool."),
        ("October 2026", "Oct. 2026: Acme acquired Beta, a data tool."),
        ("September 2026", "PITTSBURGH, Sept. 16, 2026 -- Acme acquired Beta, a data tool."),
        ("September 2026", "In 2026 Acme acquired Beta, a data tool, on Wednesday (Sept. 30)."),
        ("May 5, 2026", "Acme acquired Beta, a data tool, on May 05, 2026."),
        ("March 5, 2026", "Acme acquired Beta, a data tool. 5 March 2026"),
        ("June 8, 2026", "Published 2026-06-08. Acme acquired Beta, a data tool."),
    ],
)
def test_a_date_the_source_states_in_any_format_stays(written, stated):
    assert dated_line(f"{written}: {ACQUIRED}", stated) == f"{written}: {ACQUIRED}"


def test_a_date_in_the_pages_address_counts():
    url = "https://techcrunch.com/2026/07/01/acme-beta"

    assert dated_line(f"July 1, 2026: {ACQUIRED}", f"In 2026 {ACQUIRED}", url).startswith("July 1")


def test_an_articles_own_date_counts():
    line = dated_line(
        f"July 1, 2026: {ACQUIRED}",
        f"In 2026 {ACQUIRED}",
        published="Fri, 03 Jul 2026 10:00:00 GMT",
    )

    assert line.startswith("July 1, 2026")


def test_a_month_elsewhere_in_an_article_from_that_year_counts():
    # Nubank's Monzo news: "(Sept. 30)", no year, in an article published on October 1.
    line = dated_line(
        f"September 2026: {ACQUIRED}",
        f"In 2026 {ACQUIRED}\n\n" + "Other news followed. " * 80 + "\n\nIt said so on (Sept. 30).",
        published="Thu, 01 Oct 2026 10:47:48 GMT",
    )

    assert line.startswith("September 2026")


def test_a_reused_sources_short_passage_keeps_its_date():
    source = Source(
        id=1,
        url="https://press.example/a",
        title="Page",
        groups=["news_deals"],
        content=f"In 2026, {ACQUIRED}",
        reused=True,
    )
    brief = brief_with(developments=[Bullet(text=f"March 2026: {ACQUIRED}", source_ids=[1])])
    facts = [Fact(section="developments", claim=ACQUIRED, source_ids=[1])]

    assert check_brief(brief, facts, [source])[0].developments[0].text.startswith("March 2026")
