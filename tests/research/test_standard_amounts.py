"""Money amounts shown as a number and a word (2026-11-07): "$100 thousand", never
"$100K" or "$100,000". The value never changes."""

import pytest

from firmfinds.core.models import Brief, Bullet
from firmfinds.research.amounts import standard_amounts, with_standard_amounts
from firmfinds.research.checks import figures_in


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("ARR of $100,000 or more", "ARR of $100 thousand or more"),
        ("ARR over $100K", "ARR over $100 thousand"),
        ("$3,427.2 million in FY2025", "$3.4272 billion in FY2025"),
        ("net income of $1,972mm", "net income of $1.972 billion"),
        ("a €2.5bn deal", "a €2.5 billion deal"),
        ("$0.5 million", "$500 thousand"),
        ("SEK 27,080m", "SEK 27.08 billion"),
        ("VND1,718 billion", "VND 1.718 trillion"),
        ("$30B–$42B", "$30 billion–$42 billion"),
        ("guidance of $1.01-1.03B", "guidance of $1.01-1.03 billion"),
    ],
)
def test_amounts_become_a_number_and_a_word(written, shown):
    assert standard_amounts(written) == shown


@pytest.mark.parametrize(
    "kept",
    [
        "Q3 2026 revenue was $1.20 billion.",  # already standard: its digits stay
        "a share price of $347.10",  # under a thousand
        "a fee of $1,234.56",  # cents: written out on purpose
        "4,720 customers and 250 million users",  # not money
        "founded in 2010",
        "$950–1,050 million",  # a range sharing one unit: changing it would break it
        "₹500 crore",  # Indian units stay as written
    ],
)
def test_other_numbers_are_left_alone(kept):
    assert standard_amounts(kept) == kept


@pytest.mark.parametrize(
    "written", ["$3,427.2 million", "$1,972mm", "$100,000", "SEK 27,080m", "$100K"]
)
def test_the_value_is_the_same_to_the_checks(written):
    value = next(f for f in figures_in(written) if f.startswith("=") and "|" not in f)
    assert value in figures_in(standard_amounts(written))


def test_the_shown_brief_changes_and_the_checked_one_does_not():
    brief = Brief(
        tldr=[],
        financials=[Bullet(text="Revenue: $3,427.2 million.", source_ids=[1])],
        developments=[],
        deals=[],
        growth=[Bullet(text="Upsell to $100K+ accounts.", source_ids=[])],
        people=[],
        questions=["How will the $5B buyback be funded?"],
        financial_summary="Cash of $45,317 million.",
    )
    shown = with_standard_amounts(brief)
    assert shown.financials[0].text == "Revenue: $3.4272 billion."
    assert shown.growth[0].text == "Upsell to $100 thousand+ accounts."
    assert shown.questions == ["How will the $5 billion buyback be funded?"]
    assert shown.financial_summary == "Cash of $45.317 billion."
    assert brief.financials[0].text == "Revenue: $3,427.2 million."
