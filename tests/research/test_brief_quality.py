"""A brief that reads finished: quiet marks on partly confirmed lines, developments in
order, the right gap for a public company, and each phone number once (2026-11-08)."""

from datetime import UTC, datetime

import pytest

from firmfinds.accounts.briefs import SavedBriefText
from firmfinds.ask.answer import passages_in
from firmfinds.core.models import Bullet, CompanyChannel
from firmfinds.research.changes import bullets as brief_lines
from firmfinds.research.checks import newest_first, phones_shown_once
from firmfinds.research.render import Citer, render_bullet, with_core_figures
from firmfinds.web.app import brief_html


def channel(kind: str, label: str, value: str) -> CompanyChannel:
    return CompanyChannel(channel=kind, label=label, value=value, source_ids=[1])


def test_a_partly_confirmed_line_is_marked_after_its_citations():
    line = Bullet(text="Acme sells software.", source_ids=[3], tag="unconfirmed")

    assert render_bullet(line, Citer()) == "- Acme sells software. [1] **⚠ Partly confirmed**"


def test_the_mark_explains_itself_on_the_page():
    page = brief_html("## TL;DR\n\n- Acme sells software. **⚠ Partly confirmed**\n")["html"]

    assert 'class="tag tone-caution partly-mark"' in page and "data-tip=" in page


def test_the_mark_is_not_counted_as_a_change():
    marked = "## Recent developments\n\n- June 2026: Acme grew. [1] **⚠ Partly confirmed**\n"

    assert brief_lines(marked)["Recent developments"] == ["June 2026: Acme grew."]


def test_ask_your_briefs_still_knows_a_line_is_partly_confirmed():
    markdown = "## Recent developments\n\n- June 2026: Acme grew. [1] **⚠ Partly confirmed**\n"
    brief = {"markdown": markdown, "sources": {"1": {"url": "https://acme.example", "title": "A"}}}
    saved = SavedBriefText(1, "Acme", datetime(2026, 11, 8, tzinfo=UTC), brief)

    assert [(p.text, p.unconfirmed) for p in passages_in(saved)] == [
        ("June 2026: Acme grew.", True)
    ]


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


@pytest.mark.parametrize(
    "figure",
    [
        "Profitability: GAAP operating income was $75 million.",
        "Profitability: Non-GAAP net income of $5 million.",
    ],
)
def test_a_public_company_is_missing_its_market_cap_not_its_funding(figure):
    assert shown_labels("Revenue: $1 billion.", figure) == [
        "Market cap: not found in the sources checked"
    ]


def test_a_private_company_is_still_missing_funding_and_valuation():
    assert shown_labels("Revenue: $1 million.", "Profitability: Net loss of $2 million.") == [
        "Funding: not found in the sources checked",
        "Valuation: not found in the sources checked",
    ]


def test_gaap_figures_with_a_funding_round_are_still_a_private_company():
    lines = ("Revenue: $1 billion.", "Profitability: GAAP net loss.", "Funding: Series E in 2026.")

    assert shown_labels(*lines) == ["Valuation: not found in the sources checked"]


def test_fiscal_years_alone_do_not_make_a_company_public():
    lines = ("Revenue: $9 million in fiscal year 2025.", "Profitability: Net income of $1 million.")

    assert shown_labels(*lines) == [
        "Funding: not found in the sources checked",
        "Valuation: not found in the sources checked",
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


def test_a_number_under_two_teams_is_shown_once_with_its_extension():
    kept = phones_shown_once(
        [
            channel("general", "Main phone", "+1 866 329 4466 (press 1 when it answers)"),
            channel("sales", "Main phone line", "+1 866 329 4466"),
        ]
    )

    assert [(c.channel, c.label, c.value) for c in kept] == [
        ("sales", "Main phone line", "+1 866 329 4466 (press 1 when it answers)")
    ]


def test_two_extensions_and_two_emails_stay():
    written = [
        channel("sales", "Sales", "+1 866 329 4466 (press 1 when it answers)"),
        channel("general", "Support", "+1 866 329 4466 (press 2 when it answers)"),
        channel("sales", "Email", "sales@acme.example"),
        channel("general", "Email", "sales@acme.example"),
    ]

    assert len(phones_shown_once(written)) == 4
