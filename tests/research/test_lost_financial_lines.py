"""True financial lines the checks used to remove, found by replaying saved briefs
(2026-11-07): a figure written another way, printed only on the cited page, or sharing a
line with one wrong number. Invented figures must still go."""

from firmfinds.core.models import Brief, Bullet, Fact, Source
from firmfinds.research.checks import check_brief, check_financial_summary


def page(source_id: int, content: str, url: str = "") -> Source:
    return Source(
        id=source_id,
        url=url or f"https://acme.example/{source_id}",
        title="Page",
        groups=["financials"],
        content=content,
    )


def brief_with(financials: list[Bullet], summary: str = "") -> Brief:
    return Brief(
        tldr=[],
        financials=financials,
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
        financial_summary=summary,
    )


def fact(claim: str, *source_ids: int) -> Fact:
    return Fact(section="financials", claim=claim, source_ids=list(source_ids))


def kept_lines(line: str, facts: list[Fact], sources: list[Source]) -> tuple[list[str], list[str]]:
    brief = brief_with([Bullet(text=line, source_ids=[1], tag="reported")])
    cleaned, removed = check_brief(brief, facts, sources)
    return [b.text for b in cleaned.financials], removed


def test_a_hundred_thousand_written_out_matches_100k():
    line = "Key metric: 4,720 customers with ARR of $100,000 or more."
    facts = [fact("Q2 2026: 4,720 customers with ARR over $100K.", 1)]
    assert kept_lines(line, facts, [page(1, "about the company")])[0] == [line]


def test_mm_means_million_and_is_shown_in_words():
    line = "Profitability: FY2024 net income was $1.97 billion."
    facts = [fact("Nubank reported annual net income of $1,972mm in 2024.", 1)]
    lines, _ = kept_lines(line, facts, [page(1, "results")])
    assert lines == ["Profitability: FY2024 net income was $1,972 million."]


def test_a_rounded_figure_of_an_amount_written_in_full_stays_rounded():
    line = "Market cap: about $5.07 trillion as of October 27, 2026."
    facts = [fact("Market capitalisation was $5,065,640,247,296 on October 27, 2026.", 1)]
    assert kept_lines(line, facts, [page(1, "market data")])[0] == [line]


def test_an_amount_printed_on_the_cited_page_counts():
    line = "Profitability: non-GAAP operating income was $257 million in Q2 2026."
    sources = [page(1, "Non-GAAP operating income of $257.0 million for Q2 2026.")]
    assert kept_lines(line, [fact("Q2 2026 revenue was $1.12 billion.", 1)], sources)[0] == [line]


def test_a_cited_page_does_not_back_an_amount_in_another_unit():
    line = "Profitability: operating income was $257 billion in Q2 2026."
    sources = [page(1, "Operating income of $257.0 million for Q2 2026.")]
    lines, removed = kept_lines(line, [fact("Q2 2026 revenue was $1.12 billion.", 1)], sources)
    assert lines == [] and removed


def test_a_video_page_does_not_back_a_figure():
    line = "Profitability: operating income was $257 million in Q2 2026."
    sources = [page(1, "Operating income of $257 million.", "https://youtube.com/watch?v=1")]
    lines, _ = kept_lines(line, [fact("Q2 2026 revenue was $1.12 billion.", 1)], sources)
    assert lines == []


def test_one_wrong_part_is_trimmed_and_the_true_revenue_stays():
    line = (
        "Revenue: Q3 2026 was $1.20 billion, up 35% year-over-year; "
        "Full-year 2025 was $3.43 billion, up 28% year-over-year."
    )
    facts = [fact("Q3 2026 revenue was $1.20 billion, up 35% year-over-year.", 1)]
    lines, removed = kept_lines(line, facts, [page(1, "Q3 2026 results")])
    assert lines == ["Revenue: Q3 2026 was $1.20 billion, up 35% year-over-year."]
    assert "3.43" in removed[0] and "Full-year 2025" in removed[0]


def test_a_wrong_first_part_keeps_the_label():
    line = "Revenue: FY2025 was $4.43 billion. Q3 2026 was $1.20 billion."
    facts = [fact("Q3 2026 revenue was $1.20 billion.", 1)]
    lines, _ = kept_lines(line, facts, [page(1, "Q3 2026 results")])
    assert lines == ["Revenue: Q3 2026 was $1.20 billion."]


def test_a_line_with_no_true_part_is_still_removed():
    line = "Revenue: FY2025 was $4.43 billion; Q3 2026 was $1.31 billion."
    lines, removed = kept_lines(
        line, [fact("Q3 2026 revenue was $1.20 billion.", 1)], [page(1, "")]
    )
    assert lines == [] and "not found" in removed[0]


def test_a_decimal_point_is_not_a_place_to_split():
    line = "Profitability: net income was $2.87 billion (approx. 17.6% margin) and $1.06 billion."
    facts = [fact("FY2025 net income was $2.87 billion, a 17.6% margin.", 1)]
    lines, _ = kept_lines(line, facts, [page(1, "results")])
    assert lines == []  # $1.06 billion is in no part of its own, so the whole line goes


def summary_kept(summary: str, shown: str) -> bool:
    brief = brief_with(
        [
            Bullet(text=shown, source_ids=[1], tag="reported"),
            Bullet(text="Cash: $7.84 billion.", source_ids=[1], tag="reported"),
        ],
        summary,
    )
    return bool(check_financial_summary(brief)[0].financial_summary)


def test_the_summary_may_round_a_percentage_shown():
    assert summary_kept("Growing 14% a year.", "Revenue: $44.28 billion, up 13.7%.")


def test_the_summary_may_not_cut_a_percentage_down():
    assert not summary_kept("Growing 13% a year.", "Revenue: $44.28 billion, up 13.66%.")
