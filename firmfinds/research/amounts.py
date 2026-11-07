"""Money amounts written one way in the shown brief: a number and a word, "$100 thousand",
"$1.972 billion", never "$100K", "$1,972mm" or "$100,000". A long run of digits reads as
if part of it were missing (2026-11-07).

Only the shown text changes. The checks compare amounts by value, so "$3,427.2 million"
and "$3.4272 billion" are the same figure to them, and the value is kept exactly: nothing
is rounded.
"""

import re
from decimal import Decimal

from firmfinds.core.models import Brief
from firmfinds.research.checks import (
    AMOUNT_NUMBER,
    AMOUNT_PATTERN,
    CURRENCY_TOUCHING,
    NUMBER_PATTERN,
    UNIT_POWERS,
    currency_around,
)

UNIT_WORDS = ((12, "trillion"), (9, "billion"), (6, "million"), (3, "thousand"))
SMALLEST = Decimal(1000)
# A number just before, as in "$950–1,050 million" or "$1.01-1.03B": the unit belongs to
# both numbers, so only its word may change, not its scale.
RANGE_BEFORE = re.compile(r"\d\s{0,2}(?:-|–|—|to)\s{0,2}\D{0,4}$")


def in_words(value: Decimal) -> str:
    """1972000000 -> "1.972 billion"; 100000 -> "100 thousand"."""
    for power, word in UNIT_WORDS:
        if value >= Decimal(1).scaleb(power):
            number = value.scaleb(-power).normalize()
            return f"{number:f} {word}"
    return f"{value.normalize():f}"


def unit_word(unit: str) -> str:
    """The word for a unit's scale: "B" -> "billion", "mm" -> "million"."""
    return dict(UNIT_WORDS)[UNIT_POWERS[unit.lower()] // 3 * 3]


def standard_amounts(text: str) -> str:
    """Each money amount of a thousand or more as a number and a word."""
    text = CURRENCY_TOUCHING.sub(r"\1 ", text)

    def with_unit(match: re.Match) -> str:
        shown = match.group(0)
        if not re.fullmatch(rf"{AMOUNT_NUMBER}\s{{0,3}}\w+", shown):
            return shown
        number, unit = match.group(1), match.group(2)
        power = UNIT_POWERS[unit.lower()]
        if power % 3:  # lakh, crore: Indian units, kept as written
            return shown
        if RANGE_BEFORE.search(text[: match.start()]):
            return f"{number} {unit_word(unit)}"
        if not currency_around(text, match):
            return shown
        standard = in_words(Decimal(number.replace(",", "")).scaleb(power))
        if standard.endswith(f" {unit_word(unit)}"):
            return f"{number} {unit_word(unit)}"  # "$1.20 billion" keeps the digits it shows
        return standard

    text = AMOUNT_PATTERN.sub(with_unit, text)

    def written_out(match: re.Match) -> str:
        shown = match.group(0)
        digits = shown.replace(",", "")
        if (
            not digits.isdigit()
            or Decimal(digits) < SMALLEST
            or RANGE_BEFORE.search(text[: match.start()])
            or text[match.end() : match.end() + 1] in (".", ",")  # "$1,234.56", "$2,0"
            and text[match.end() + 1 : match.end() + 2].isdigit()
            or not currency_around(text, match)
        ):
            return shown
        return in_words(Decimal(digits))

    return NUMBER_PATTERN.sub(written_out, text)


def with_standard_amounts(brief: Brief) -> Brief:
    """A copy of the brief whose amounts are shown in the standard way."""
    shown = brief.model_copy(deep=True)
    for section in ("tldr", "financials", "developments", "deals", "growth"):
        for bullet in getattr(shown, section):
            bullet.text = standard_amounts(bullet.text)
    shown.financial_summary = standard_amounts(shown.financial_summary)
    shown.questions = [standard_amounts(question) for question in shown.questions]
    return shown
