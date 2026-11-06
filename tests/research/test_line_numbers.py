"""Numbers outside the financial check, and citations a reader can follow: a number on no
page of the run goes, however the page wrote it, and a financial figure cites a page that
prints it. Measured on saved briefs (2026-11-06), so true lines must stay."""

import pytest

from firmfinds.core.models import Brief, Bullet, Fact, Source
from firmfinds.research.checks import (
    check_brief,
    digit_runs,
    invented_numbers,
    restore_rounded_amounts,
)


def page(source_id: int, content: str, url: str = "") -> Source:
    return Source(
        id=source_id,
        url=url or f"https://acme.example/{source_id}",
        title="Page",
        groups=["overview"],
        content=content,
    )


def brief_with(**sections) -> Brief:
    empty = {
        "tldr": [],
        "financials": [],
        "developments": [],
        "deals": [],
        "growth": [],
        "people": [],
        "questions": [],
    }
    return Brief(**(empty | sections))


def fact(claim: str, *source_ids: int, section="financials") -> Fact:
    return Fact(section=section, claim=claim, source_ids=list(source_ids))


@pytest.mark.parametrize(
    ("written", "on_the_page"),
    [
        ("82.6", "82,6 triệu người dùng"),
        ("20,600", "Hơn 20.600 kênh"),
        ("1,200", "1 200 clients"),
        ("257", "$257.0 million"),
        ("149,967", "Revenues 149,967 149,216"),
    ],
)
def test_a_number_counts_however_a_page_writes_it(written, on_the_page):
    assert invented_numbers(f"It has {written} users.", set(), [page(1, on_the_page)]) == set()


def test_two_years_side_by_side_stay_two_numbers():
    assert {"2025", "2026"} <= digit_runs("FY 2025 2026 results")


def test_an_invented_deal_figure_is_removed_and_explained():
    invented = Bullet(
        text="September 26, 2019: Acme bought Initech for EUR 21.5 million.", source_ids=[1]
    )
    pages = [page(1, "On September 26, 2019 Acme announced it bought Initech.")]

    cleaned, removed = check_brief(brief_with(deals=[invented]), [], pages)

    assert cleaned.deals == []
    assert "21.5" in removed[0] and removed[0].startswith("deals:")


@pytest.mark.parametrize("section", ["tldr", "developments", "deals"])
def test_a_true_detail_from_a_cited_page_stays(section):
    line = Bullet(text="March 3, 2026: Acme serves 9,000 clients.", source_ids=[1])
    pages = [page(1, "March 3, 2026. Acme now serves 9.000 clients.")]

    cleaned, removed = check_brief(brief_with(**{section: [line]}), [], pages)

    assert len(getattr(cleaned, section)) == 1 and removed == []


def test_a_number_from_a_fact_stays_though_its_page_writes_it_differently():
    line = Bullet(text="Acme hit 75 million users.", source_ids=[1])
    facts = [fact("Acme hit 75 million users.", 2, section="tldr")]

    cleaned, removed = check_brief(brief_with(tldr=[line]), facts, [page(1, "No figures.")])

    assert len(cleaned.tldr) == 1 and removed == []


def test_a_number_only_on_a_page_the_line_does_not_cite_is_removed():
    line = Bullet(text="Acme has 4,400 clients.", source_ids=[1])
    pages = [page(1, "Acme sells software."), page(2, "Acme has 4,400 clients.")]

    cleaned, removed = check_brief(brief_with(tldr=[line]), [], pages)

    assert cleaned.tldr == [] and "4,400" in removed[0]


def test_an_analysis_may_use_any_page_but_not_an_invented_number():
    kept = Bullet(text="Growth slowed from 77% to 17%.", source_ids=[])
    invented = Bullet(text="It holds nearly 80 million users.", source_ids=[])
    pages = [page(1, "Growth of 77% then 17%."), page(2, "Acme sells software.")]

    cleaned, removed = check_brief(brief_with(growth=[kept, invented]), [], pages)

    assert [b.text for b in cleaned.growth] == [kept.text]
    assert all(b.tag == "analysis" for b in cleaned.growth)
    assert removed[0].startswith("growth:") and "80" in removed[0]


def test_a_financial_figure_also_cites_the_page_that_prints_it():
    line = Bullet(text="Key metric: 31.2 million paid users.", source_ids=[1])
    pages = [page(1, "Canva grew."), page(2, "31.2 million paid users.")]
    facts = [fact("Canva has 31.2 million paid users.", 1, 2)]

    cleaned, removed = check_brief(brief_with(financials=[line]), facts, pages)

    assert cleaned.financials[0].source_ids == [1, 2] and removed == []


@pytest.mark.parametrize(
    ("analyst_gave", "printed_there", "url"),
    [
        (2, "No figures here.", ""),  # the analyst's page doesn't print it
        (9, "", ""),  # a source that doesn't exist
        (2, "31.2 million paid users.", "https://www.youtube.com/watch?v=x"),  # a video
    ],
)
def test_no_source_is_added_unless_it_is_real_strong_and_prints_the_figure(
    analyst_gave, printed_there, url
):
    line = Bullet(text="Key metric: 31.2 million paid users.", source_ids=[1])
    pages = [page(1, "Canva grew."), page(2, printed_there, url)]
    facts = [fact("Canva has 31.2 million paid users.", 1, analyst_gave)]

    cleaned, _ = check_brief(brief_with(financials=[line]), facts, pages)

    assert cleaned.financials[0].source_ids == [1]


def test_a_page_the_analyst_did_not_give_is_not_added_even_if_it_prints_the_figure():
    line = Bullet(text="Key metric: 31.2 million paid users.", source_ids=[1])
    pages = [page(1, "Canva grew."), page(2, "31.2 million paid users.")]
    facts = [fact("Canva has 31.2 million paid users.", 1)]

    cleaned, _ = check_brief(brief_with(financials=[line]), facts, pages)

    assert cleaned.financials[0].source_ids == [1]


def test_nothing_is_added_when_a_cited_page_prints_the_figure_or_it_is_only_a_year():
    printed = Bullet(text="Revenue: $40.5 million.", source_ids=[1])
    year = Bullet(text="Founded in 2015 by engineers.", source_ids=[1])
    pages = [page(1, "Revenue of $40.5 million."), page(2, "$40.5 million, founded 2015.")]
    facts = [fact("Revenue of $40.5 million; founded in 2015.", 2)]

    cleaned, _ = check_brief(brief_with(financials=[printed, year]), facts, pages)

    assert [b.source_ids for b in cleaned.financials] == [[1], [1]]


def test_at_most_two_sources_are_added_to_a_line():
    line = Bullet(text="Metrics: 11.5, 22.5 and 33.5.", source_ids=[1])
    pages = [page(1, "None."), page(2, "11.5"), page(3, "22.5"), page(4, "33.5")]
    facts = [fact("11.5 and 22.5 and 33.5.", 2, 3, 4)]

    cleaned, _ = check_brief(brief_with(financials=[line]), facts, pages)

    assert len(cleaned.financials[0].source_ids) == 3


@pytest.mark.parametrize(
    "line",
    [
        "June 8, 2026: Shareholders met.",
        "2026-06-05: Shareholders met.",
        "On 8 June the shareholders met.",
        "Shareholders met on Sept. 8.",
    ],
)
def test_a_date_is_not_a_number_to_look_for(line):
    # Dated from the article's published date, which the page's text doesn't print.
    assert invented_numbers(line, set(), [page(1, "Shareholders met.")]) == set()


def test_a_number_beside_a_date_is_still_looked_for():
    line = "June 8, 2026: Acme bought Initech for $47 million."

    assert invented_numbers(line, set(), [page(1, "Acme bought Initech.")]) == {"47"}


@pytest.mark.parametrize(
    ("line", "fact_text", "expected"),
    [
        ("Cash: $3.68 billion.", "Cash was $3,679.9 million.", "Cash: $3,679.9 million."),
        (
            "Cash: about $3.7 billion.",
            "Cash was $3,679.9 million.",
            "Cash: about $3,679.9 million.",
        ),
        ("Value: $97 billion.", "Valued at $96.83 billion.", "Value: $96.83 billion."),
        ("Sales: EUR 1.25 million.", "Sales of EUR 1,248 thousand.", "Sales: EUR 1,248 thousand."),
    ],
)
def test_a_rounded_amount_becomes_the_exact_sourced_one(line, fact_text, expected):
    assert restore_rounded_amounts(line, [fact(fact_text, 1)]) == expected


@pytest.mark.parametrize(
    ("line", "facts"),
    [
        ("Cash: $3.6 billion.", ["Cash was $3,679.9 million."]),  # wrong rounding
        ("Cash: $3.7 billion.", ["Cash was $3,700 thousand."]),  # another scale
        ("Sales: €3.68 billion.", ["Sales of $3,679.9 million."]),  # another currency
        ("Revenue: $4 billion.", ["Revenue of $4.2 billion."]),  # too few digits to say
        (
            "Cash: $3.68 billion.",
            ["Debt of $3.681 billion.", "Cash of $3,679.9 million."],
        ),  # which?
        ("Cash: $3.68 billion.", ["Cash of $3.68 billion and debt of $3,679.9 million."]),  # exact
        ("Cash: $3.68 billion.", ["Up 12% on last year."]),
    ],
)
def test_an_amount_stays_as_written_unless_one_source_amount_clearly_rounds_to_it(line, facts):
    assert restore_rounded_amounts(line, [fact(claim, 1) for claim in facts]) == line


def test_a_true_rounded_figure_keeps_its_line_and_an_invented_one_still_goes():
    rounded = Bullet(text="Cash: $3.68 billion.", source_ids=[1])
    invented = Bullet(text="Debt: $9.15 billion.", source_ids=[1])
    pages = [page(1, "Cash and equivalents of $3,679.9 million.")]
    facts = [fact("Cash was $3,679.9 million.", 1)]

    cleaned, removed = check_brief(brief_with(financials=[rounded, invented]), facts, pages)

    assert [b.text for b in cleaned.financials] == ["Cash: $3,679.9 million."]
    assert len(removed) == 1 and "9.15" in removed[0]
