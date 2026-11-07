"""A market cap that may no longer hold is marked, not removed (2026-11-07): briefs showed
Datadog's from an FY2024 profile and VNG's from September 2024 as if current."""

from datetime import date

import pytest

from firmfinds.core.models import Brief, Bullet
from firmfinds.research.checks import mark_stale_market_cap

TODAY = date(2026, 11, 7)


def market_cap_after_marking(text: str, tag: str = "estimate") -> str:
    brief = Brief(
        tldr=[],
        financials=[Bullet(text=text, source_ids=[] if tag == "unavailable" else [1], tag=tag)],
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
    )
    return mark_stale_market_cap(brief, TODAY).financials[0].text


@pytest.mark.parametrize(
    ("line", "marked"),
    [
        (
            "Market cap: $78.61 billion as of FY2024.",
            "Market cap: $78.61 billion as of FY2024 (may be outdated)",
        ),
        (
            "Market cap: about 13 trillion VND as of September 2024.",
            "Market cap: about 13 trillion VND as of September 2024 (may be outdated)",
        ),
        (
            "Market cap: a third-party profile lists $78.61 billion.",
            "Market cap: a third-party profile lists $78.61 billion (date not stated; may be "
            "outdated)",
        ),
    ],
)
def test_an_old_or_undated_market_cap_is_marked(line, marked):
    assert market_cap_after_marking(line) == marked


@pytest.mark.parametrize(
    "line",
    [
        "Market cap: $98.31 billion as of October 8, 2026.",
        "Market cap: $119 billion as of November 4, 2026.",
        "Market cap: $96.83 billion in Q3 2026.",
        "Market cap: $4.2 billion as of August 2026.",  # three months: still fresh
    ],
)
def test_a_recent_market_cap_is_left_alone(line):
    assert market_cap_after_marking(line) == line


def test_other_lines_and_not_found_lines_are_left_alone():
    assert market_cap_after_marking("Valuation: $10 billion in 2021.") == (
        "Valuation: $10 billion in 2021."
    )
    not_found = "Market cap: not found in the sources checked"
    assert market_cap_after_marking(not_found, tag="unavailable") == not_found


def test_marking_twice_marks_once():
    brief = Brief(
        tldr=[],
        financials=[Bullet(text="Market cap: $5 billion in 2024.", source_ids=[1])],
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
    )
    twice = mark_stale_market_cap(mark_stale_market_cap(brief, TODAY), TODAY)
    assert twice.financials[0].text == "Market cap: $5 billion in 2024 (may be outdated)"
