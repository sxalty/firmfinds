"""A brief that reads finished: quiet marks on partly confirmed lines, developments in
order, the right gap for a public company, and each phone number once (2026-11-08)."""

from firmfinds.core.models import Bullet
from firmfinds.research.checks import newest_first
from firmfinds.research.render import Citer, render_bullet, with_core_figures
from firmfinds.web.sheet_html import brief_html


def test_a_partly_confirmed_line_is_marked_after_its_citations():
    line = Bullet(text="Acme sells software.", source_ids=[3], tag="unconfirmed")

    assert render_bullet(line, Citer()) == "- Acme sells software. [1] **⚠ Partly confirmed**"


def test_the_mark_explains_itself_on_the_page():
    page = brief_html("## TL;DR\n\n- Acme sells software. **⚠ Partly confirmed**\n")["html"]

    assert 'class="tag tone-caution partly-mark"' in page and "data-tip=" in page


def test_developments_are_newest_first_whatever_way_they_are_dated():
    written = [
        "2025: Older news.",
        "Q4 2026: A quarter.",
        "2026: Only the year.",
        "November 4, 2026: A day.",
        "First half of 2024: A half.",
        "2026-02: A numeric month.",
    ]
    ordered = sorted((Bullet(text=text) for text in written), key=newest_first)

    assert [bullet.text.split(":")[0] for bullet in ordered] == [
        "November 4, 2026",
        "Q4 2026",
        "2026-02",
        "2026",
        "2025",
        "First half of 2024",
    ]


def shown_labels(*lines: str) -> list[str]:
    return [
        b.text for b in with_core_figures([Bullet(text=t) for t in lines]) if "not found" in b.text
    ]


def test_saying_there_are_no_gaap_figures_does_not_make_a_company_public():
    lines = ("Revenue: $1 million.", "Profitability: profitable, but no GAAP figures published.")

    assert "Market cap: not found in the sources checked" not in shown_labels(*lines)


def test_a_sentence_with_a_colon_is_not_a_date():
    line = Bullet(text="Datadog said in a long statement about 2024: results improved.")

    assert newest_first(line) == (0, 0, 0)


def test_a_public_company_loses_a_funding_gap_the_writer_added():
    lines = with_core_figures(
        [
            Bullet(text="Revenue: $1 billion."),
            Bullet(text="Profitability: GAAP net income of $5 million."),
            Bullet(text="Funding: not found in the sources checked", tag="unavailable"),
        ]
    )

    assert not any(b.text.startswith("Funding") for b in lines)
