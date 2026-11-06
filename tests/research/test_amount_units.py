"""The figure check on financial lines: an amount only counts as backed up by a fact with
the same value, in the same scale and currency. A brief off by a factor of 1,000, or quoting
yen as dollars, is the worst kind of mistake it can make. True lines must stay too: a
test only catches cases someone thought of, so changes here are also replayed on saved
briefs (evals/replay_checks.py)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from firmfinds.core.models import Brief, Bullet, Fact, Source
from firmfinds.research.checks import check_brief, figures_in, unsupported_numbers


def problems(line: str, fact: str) -> set[str]:
    return unsupported_numbers(line, figures_in(fact))


@pytest.mark.parametrize(
    "line, fact",
    [
        ("Revenue: $500K", "Revenue was $500 million"),
        ("Revenue: $500 thousand", "Revenue was $500 million"),
        ("Revenue: $500 million", "Revenue was $500 thousand"),
        ("Revenue: ₹500 crore", "Revenue was ₹500 lakh"),
        ("Revenue: 5 tỷ đồng", "Doanh thu 5 triệu đồng"),
        ("Revenue: Rp500 million", "Revenue was Rp500 thousand"),
        ("Revenue: $1.20 million", "Revenue was $1.20 billion"),
    ],
)
def test_a_figure_in_the_wrong_scale_is_caught(line, fact):
    assert problems(line, fact)


@pytest.mark.parametrize(
    "line, fact",
    [
        ("Revenue: $500 million", "Revenue was ¥500 million"),
        ("Revenue: $500 million", "Revenue was €500 million"),
        ("Revenue: €500 million", "Revenue was £500 million"),
        ("Revenue: $5 trillion", "Revenue was 5 trillion VND"),
        ("Revenue: $5 trillion", "Revenue was VND 5 trillion"),
        ("Revenue: $500 million", "Revenue was 500 million euros"),
        ("Revenue: $500 million", "Revenue was SEK 500m"),
        ("Revenue: $500 million", "Revenue was Rp500 million"),
        ("Revenue: A$500 million", "Revenue was C$500 million"),
        ("Revenue: JPY 500 million", "Revenue was CNY 500 million"),
        ("Revenue: $500,000,000", "Revenue was €500,000,000"),
        ("Revenue: $500 million", "Revenue was €500,000,000"),
    ],
)
def test_a_figure_in_the_wrong_currency_is_caught(line, fact):
    assert problems(line, fact)


@pytest.mark.parametrize(
    "line, fact",
    [
        # How real saved briefs and their facts write the same figure.
        ("Revenue: $1,200 million", "Revenue was $1.20 billion"),
        ("Revenue: US$1.2bn", "Revenue was $1.2 billion"),
        ("Revenue: USD 1.2 billion", "Revenue was US$1,200m"),
        ("Revenue: $97.47B", "Market cap of $97.47 billion"),
        ("Operating loss: $(44) million", "Operating loss was $44 million"),
        ("Loss: (286) VND Bn", "Net loss of VND 286 billion"),
        ("Revenue: SEK 27,080m", "Revenue of SEK 27,080 million"),
        ("Revenue: Rp149,967 billion", "Revenue of Rp149,967 billion"),
        ("Revenue: ₫1,200 billion", "Revenue was VND 1,200 billion"),
        ("Revenue: €1.2 billion", "Revenue was 1.2 billion euros"),
        ("Revenue: £3bn", "Revenue was GBP 3 billion"),
        ("Revenue: ¥500 million", "Revenue was JPY 500 million"),
        ("Revenue: ¥500 million", "Revenue was CNY 500 million"),
        ("Revenue: ₹500 crore", "Revenue was INR 500 crore"),
        ("Revenue: ₹5 billion", "Revenue was ₹500 crore"),
        ("Revenue: 5 tỷ đồng", "Doanh thu 5 tỷ đồng"),
        ("Funding: $500K", "Raised $500,000 in seed funding"),
        ("Funding: $500K", "Raised $500 thousand"),
        # A dollar with no country could be any of them: the source may just say "$".
        ("Revenue: $500 million", "Revenue was C$500 million"),
        ("Revenue: A$500 million", "Revenue was $500 million"),
        # One side doesn't name a currency, so nothing says they differ.
        ("Revenue: $500 million", "Revenue was 500 million"),
        ("Revenue: 500 million", "Revenue was €500 million"),
    ],
)
def test_the_same_figure_written_another_way_stays(line, fact):
    assert not problems(line, fact)


NUMBERS = st.integers(min_value=1, max_value=999)
SCALES = {"thousand": 3, "lakh": 5, "million": 6, "crore": 7, "billion": 9, "trillion": 12}
CURRENCIES = {"$": "dollar", "€": "euro", "£": "pound", "₹": "rupee", "₫": "dong", "₩": "won"}


@given(NUMBERS, st.sampled_from(sorted(SCALES)), st.sampled_from(sorted(SCALES)))
def test_the_same_digits_only_match_in_the_same_scale(number, scale, other):
    found = problems(f"Revenue: ${number} {scale}", f"Revenue was ${number} {other}")

    assert bool(found) == (scale != other)


@given(NUMBERS, st.sampled_from(sorted(CURRENCIES)), st.sampled_from(sorted(CURRENCIES)))
def test_the_same_amount_only_matches_in_the_same_currency(number, currency, other):
    found = problems(f"Revenue: {currency}{number} million", f"Revenue was {other}{number} million")

    assert bool(found) == (currency != other)


@given(NUMBERS)
def test_a_billion_is_a_thousand_million_and_a_million_a_thousand_thousand(number):
    assert not problems(f"Revenue: ${number},000 million", f"Revenue was ${number} billion")
    assert not problems(f"Revenue: ${number},000 thousand", f"Revenue was ${number} million")


def checked_financials(line: str, fact: str) -> list[str]:
    brief = Brief(
        tldr=[],
        financials=[Bullet(text=line, source_ids=[1], tag="reported")],
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
    )
    source = Source(
        id=1, url="https://a.example", title="Report", content=fact, groups=["overview"]
    )
    claim = Fact(section="financials", claim=fact, source_ids=[1])
    return [bullet.text for bullet in check_brief(brief, [claim], [source])[0].financials]


def test_a_brief_line_quoting_yen_as_dollars_is_removed_and_the_true_one_kept():
    assert checked_financials("Revenue: $500 million", "Revenue was ¥500 million") == []
    assert checked_financials("Revenue: ¥500 million", "Revenue was ¥500 million") == [
        "Revenue: ¥500 million"
    ]


def test_a_brief_line_off_by_a_thousand_is_removed():
    assert checked_financials("Revenue: $500K", "Revenue was $500 million") == []
