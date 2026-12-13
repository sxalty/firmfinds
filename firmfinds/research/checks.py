"""Code checks that enforce the brief's rules without another LLM call.

- Every bullet in a factual section must cite a source that exists.
- Every number in a financial bullet must appear in a sourced fact or on a strong page
  the bullet cites, and an amount must match in value whatever its unit, so the writer
  cannot invent or round figures.
- Every development and deal has a year; one without is left out (dates make them
  informative; undated ones read as generated). A month or day its source doesn't state
  is cut back to what the source does state.
- "Reported" and "Estimate" labels appear only on financial bullets.
- A financial bullet cites no video or social post, and one citing only those is removed.
- The Revenue line includes the newest whole-company figure the facts clearly state.
- Each person appears once in People to know, with every title, and only if a source
  gives one: a line with no title or a vague one ("leadership") is left out, because a
  name alone doesn't help (no blank lines; show it or remove it).
- No email address, phone number or web address appears in the brief's lines, notes or
  summary. Prep sheets show no contact details, so none are collected, and a planted
  address would become a live link.
"""

import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from firmfinds.core.models import CITED_SECTIONS, Brief, Bullet, Fact, Source
from firmfinds.core.text import EMAIL_PATTERN
from firmfinds.core.urls import is_weak_financial_source
from firmfinds.research.dates import MONTHS
from firmfinds.research.evidence import passages
from firmfinds.research.render import parse_date

NUMBER_PATTERN = re.compile(r"\d+(?:[.,]\d+)*")
# An amount with its unit: "$1.20 billion", "$1,200M", "SEK 27,080m", and the ways filings
# write them: "$(44) million" and "(286) VND Bn".
AMOUNT_NUMBER = r"\d+(?:,\d+)*(?:\.\d+)?"
# "?a": plain letters only. Ignoring case, Python also reads "ı" as "i", and a page's "5
# mıllion", a unit UNIT_POWERS doesn't hold, failed the whole brief.
AMOUNT_UNITS = (
    r"(?a:trillion|billion|million|thousand|crores?|lakhs?|tỷ|TỶ|triệu|TRIỆU|tn|bn|mn|mm|t|b|m|k)"
)
AMOUNT_UNIT = rf"\)?\s{{0,3}}(?:[A-Z]{{3}}\s{{1,3}})?({AMOUNT_UNITS})\b"
AMOUNT_PATTERN = re.compile(rf"(?<![\w.,])({AMOUNT_NUMBER}){AMOUNT_UNIT}", re.IGNORECASE)
# A range may say the unit once: "$1.19 to $1.20 billion" also means $1.19 billion. Only
# facts are read this way; in a checked text the first number is just a number, because
# "by June 2026 and $2 billion" has a year there.
AMOUNT_RANGE = re.compile(
    rf"(?<![\w.,])({AMOUNT_NUMBER})\s{{0,3}}(?:-|–|—|to|and|or)\s{{0,3}}\D{{0,4}}?"
    rf"{AMOUNT_NUMBER}{AMOUNT_UNIT}",
    re.IGNORECASE,
)
UNIT_POWERS = {"m": 6, "mn": 6, "mm": 6, "million": 6, "b": 9, "bn": 9, "billion": 9}
UNIT_POWERS |= {"t": 12, "tn": 12, "trillion": 12, "k": 3, "thousand": 3}
UNIT_POWERS |= {"lakh": 5, "lakhs": 5, "crore": 7, "crores": 7, "tỷ": 9, "triệu": 6}
# The currency an amount is in. A plain "$" could be any dollar and "¥" either yen or yuan,
# since a source may not say which; an amount naming no currency matches any.
CURRENCY_CODES = (
    "USD|EUR|GBP|JPY|CNY|RMB|INR|VND|KRW|IDR|BRL|AUD|CAD|SGD|HKD|NZD|TWD|SEK|NOK|DKK|CHF|"
    "MXN|ZAR|AED|SAR|EGP|NGN|PHP|THB|MYR|PLN|TRY|RUB|ILS|KES"
)
CURRENCY_SIGNS = {
    "US$": "USD",
    "A$": "AUD",
    "AU$": "AUD",
    "C$": "CAD",
    "CA$": "CAD",
    "S$": "SGD",
    "HK$": "HKD",
    "NZ$": "NZD",
    "NT$": "TWD",
    "R$": "BRL",
    "$": "$",
    "€": "EUR",
    "£": "GBP",
    "¥": "¥",
    "₹": "INR",
    "₫": "VND",
    "₩": "KRW",
    "Rp": "IDR",
    "RM": "MYR",
    "RMB": "CNY",
}
CURRENCY_NAMES = {
    "dollar": "$",
    "euro": "EUR",
    "pound": "GBP",
    "yen": "JPY",
    "yuan": "CNY",
    "rupee": "INR",
    "rupiah": "IDR",
    "đồng": "VND",
    "dong": "VND",
}
# Which currencies a sign that doesn't say exactly may stand for.
SIGN_COVERS = {"$": {"USD", "AUD", "CAD", "SGD", "HKD", "NZD", "TWD"}, "¥": {"JPY", "CNY"}}
CURRENCY_MARK = (
    r"US\$|AU?\$|CA?\$|S\$|HK\$|NZ\$|NT\$|R\$|\$|€|£|¥|₹|₫|₩|\bRp|\bRM\b"
    rf"|\b(?:{CURRENCY_CODES})\b"
)
CURRENCY_BEFORE = re.compile(rf"({CURRENCY_MARK})\s{{0,2}}\(?$")
CURRENCY_AFTER = re.compile(
    rf"^\s{{0,2}}(?:\b({CURRENCY_CODES})\b|(?i:\b({'|'.join(CURRENCY_NAMES)})s?\b))"
)
CURRENCY_INSIDE = re.compile(CURRENCY_MARK)
# "Rp149,967 billion": a number right after letters doesn't read as an amount on its own.
CURRENCY_TOUCHING = re.compile(rf"\b(Rp|RM|{CURRENCY_CODES})(?=\d)")
YEAR = re.compile(r"\b(?:19|20)\d\d\b")
# Bounded repeats keep these fast on long runs of spaces or characters: a typed citation
# lists at most 20 numbers of up to 3 digits.
TYPED_CITATION = re.compile(r"\s{0,3}\[(\d{1,3}(?:\s{0,3},\s{0,3}\d{1,3}){0,20})\]")
# The same numbers typed in round brackets, "…from idea to ship (5, 9)."
# Removed only when every number is one of the bullet's own sources, so a count such as
# "(603)" or "(8,100)" stays.
TYPED_SOURCE_IDS = re.compile(r"\s{0,3}\((\d{1,3}(?:\s{0,3},\s{0,3}\d{1,3}){0,20})\)")
NUMERIC_DATE = re.compile(r"^(\d{1,4})[-/.](\d{1,2})[-/.](\d{2,4})\b")
# How long before an article's publication date the event it reports may be. The VNG
# Nvidia item was 24 days before its article: a "related articles" link to old news.
NEWS_LAG = timedelta(days=7)
DATE_PATTERNS = ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d", "%d-%m-%Y", "%m/%d/%Y", "%d/%m/%Y")
DATED_SECTIONS = ("developments", "deals")
# "Reported" and "Estimate" describe figures, so they only belong in Financial transparency.
FINANCIAL_ONLY_TAGS = ("reported", "estimate")
PHONE_PATTERN = re.compile(r"\+?\(?\d{1,4}\)?(?:[\s.-]\(?\d{2,4}\)?){2,4}")
MIN_PHONE_DIGITS = 9
# A web address in the AI's own text: a page can plant one for it to repeat, and the
# sheet makes it a live link (web/sheet_html.py).
WEB_ADDRESS = re.compile(r"https?://|www\.", re.IGNORECASE)
PLANTED = "an email, phone number or web address"  # for notes, never the detail
SMALL_WORDS = {"and", "of", "the", "at", "for", "in", "&"}


def numbers_in(text: str) -> set[str]:
    """Numbers in text with thousands separators, leading zeros, and trailing decimal
    zeros removed: '$1,234.50' -> {'1234.5'}, '$5.0 billion' -> {'5'}, '2025-09-08' ->
    {'2025', '9', '8'}. Regressions: a fact dated 2025-09-08 didn't count as support for
    "September 8" (Rappi); a summary's "$5 billion" didn't match "$5.0 billion" shown
    above it, so a true summary was removed (Datadog)."""
    return {plain_number(match) for match in NUMBER_PATTERN.findall(text)}


def plain_number(number: str) -> str:
    number = number.replace(",", "")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return number.lstrip("0") or "0" if "." not in number else number


def whole_value(number: str, power: int = 0) -> str:
    """A number's exact value: ("1.20", 9) -> "=1200000000". The "=" keeps it apart from
    plain numbers, so "$1.20 billion" doesn't support "1,200 customers"."""
    value = Decimal(number.replace(",", "")).scaleb(power).normalize()
    return f"={value:f}"


def currency_around(text: str, match: re.Match) -> str | None:
    """The currency an amount is written with: before it ("€1.2 billion"), after it ("1.2
    billion euros", "5 tỷ đồng"), or inside it ("(286) VND Bn"); None if it names none."""
    before = CURRENCY_BEFORE.search(text[max(0, match.start() - 6) : match.start()])
    if before:
        return currency_named(before.group(1))
    after = CURRENCY_AFTER.search(text[match.end() : match.end() + 10])
    if after:
        return currency_named(after.group(1) or after.group(2))
    inside = CURRENCY_INSIDE.search(match.group(0))
    return currency_named(inside.group(0)) if inside else None


def currency_named(mark: str) -> str:
    return CURRENCY_SIGNS.get(mark) or CURRENCY_NAMES.get(mark.lower()) or mark


def same_currency_as(currency: str) -> set[str]:
    """Every way of naming a currency that can mean this one."""
    covered = SIGN_COVERS.get(currency, set())
    signs = {sign for sign, currencies in SIGN_COVERS.items() if currency in currencies}
    return {currency} | covered | signs


def with_currency(value: str, currency: str | None) -> str:
    return f"{value}|{currency or ''}"


def amounts_in(text: str) -> list[tuple[str, str, str | None]]:
    """Each amount as (its number, its value, its currency): "$1.20 billion" -> ("1.2",
    "=1200000000", "$")."""
    text = CURRENCY_TOUCHING.sub(r"\1 ", text)
    return [
        (
            plain_number(match.group(1)),
            whole_value(match.group(1), UNIT_POWERS[match.group(2).lower()]),
            currency_around(text, match),
        )
        for match in AMOUNT_PATTERN.finditer(text)
    ]


def numbers_outside_amounts(text: str) -> set[str]:
    return numbers_in(AMOUNT_PATTERN.sub(" ", CURRENCY_TOUCHING.sub(r"\1 ", text)))


def written_out_amounts(text: str) -> list[tuple[str, str | None]]:
    """Each number outside the amounts that could be one ("$1,200,000,000"), as (its value,
    its currency)."""
    outside = AMOUNT_PATTERN.sub(" ", CURRENCY_TOUCHING.sub(r"\1 ", text))
    return [
        (whole_value(plain_number(match.group())), currency_around(outside, match))
        for match in NUMBER_PATTERN.finditer(outside)
        if re.fullmatch(AMOUNT_NUMBER, plain_number(match.group()))
    ]


def figures_in(text: str) -> set[str]:
    """What a text can back up: its numbers and the exact value of each amount, alone and
    with its currency, including amounts written out in full ("$1,200,000,000")."""
    spaced = CURRENCY_TOUCHING.sub(r"\1 ", text)
    range_starts = [
        (
            whole_value(match.group(1), UNIT_POWERS[match.group(2).lower()]),
            currency_around(spaced, match),
        )
        for match in AMOUNT_RANGE.finditer(spaced)
    ]
    amounts = [(value, currency) for _, value, currency in amounts_in(text)]
    known = numbers_in(text)
    for value, currency in (*written_out_amounts(text), *range_starts, *amounts):
        known |= {value, with_currency(value, currency)}
    return known


def amount_backed_up(value: str, currency: str | None, known: set[str]) -> bool:
    """Whether `known` has this value, in this currency or with none named."""
    if value not in known:
        return False
    return (
        currency is None
        or with_currency(value, None) in known
        or any(with_currency(value, same) in known for same in same_currency_as(currency))
    )


def in_another_currency(value: str, currency: str | None, known: set[str]) -> bool:
    """Whether `known` states this value only in currencies other than this one."""
    return (
        currency is not None
        and any(figure.startswith(f"{value}|") for figure in known)
        and not amount_backed_up(value, currency, known)
    )


def unsupported_numbers(text: str, known: set[str]) -> set[str]:
    """Numbers in `text` that `known` (from figures_in) doesn't back up. An amount must match
    in value, whatever its unit: "$1,200 million" is "$1.20 billion" (Datadog: its true
    revenue line was removed), but "$1.20 million" isn't, though the digits are the
    same, and "$500K" isn't "$500 million". It must also be in the same currency: "$500
    million" isn't "¥500 million". Only an exact match counts, so the writer can't round:
    "$3.4 billion" is not "$3,427.2 million". A number with no unit just has to appear."""
    wrong_amounts = {
        number
        for number, value, currency in amounts_in(text)
        if not amount_backed_up(value, currency, known)
    }
    written_out = written_out_amounts(text)
    wrong_currency = {
        value.removeprefix("=")
        for value, currency in written_out
        if in_another_currency(value, currency, known)
    }
    # "$100,000" is "$100K" (Datadog's customers over $100K were removed twice).
    backed_in_full = {
        value.removeprefix("=")
        for value, currency in written_out
        if amount_backed_up(value, currency, known)
    }
    return wrong_amounts | wrong_currency | (numbers_outside_amounts(text) - known - backed_in_full)


# How pages write the same number differently: "82,6", "20.600", "1 200", "257.0".
DECIMAL_ZEROS = re.compile(r"(?<=\d)[.,]0{1,2}(?!\d)")
DIGIT_SEPARATOR = re.compile(r"(?<=\d)(?:[.,]|[\s\u00a0\u202f](?=\d{3}(?!\d)))(?=\d)")
# Dates have their own stricter rules (year_in_sources, date_as_stated), and may come from
# an article's published date rather than its text.
DATE_IN_TEXT = re.compile(
    r"\b20\d\d-\d{1,2}(?:-\d{1,2})?\b"
    r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}(?:st|nd|rd|th)?\b"
    r"(?:, \d{4})?"
    r"|\b\d{1,2}(?:st|nd|rd|th)? (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b"
)
MIN_FIGURE_DIGITS = 2
MAX_ADDED_SOURCES = 2


def digit_runs(text: str) -> set[str]:
    """Each number in a page as bare digits, however it's written, so "82.6" is found in a
    Vietnamese page's "82,6" and "20,600" in "20.600" (Zalo). Lenient on purpose:
    it only decides that a number is on a page, before a line is removed or a source added."""
    plain = DECIMAL_ZEROS.sub("", text)
    return {*re.findall(r"\d+", plain), *re.findall(r"\d+", DIGIT_SEPARATOR.sub("", plain))}


def bare_digits(number: str) -> str:
    return re.sub(r"\D", "", number)


def invented_numbers(text: str, fact_numbers: set[str], pages: list[Source]) -> set[str]:
    """Numbers in a line that no fact and none of these pages states. Outside financials the
    writer may use a detail from a page it cites, so only a number in neither is invented
    (Sinch's "EUR 21.5 million" was on no page of its run and reached a brief)."""
    text = DATE_IN_TEXT.sub(" ", text)
    unsupported = unsupported_numbers(text, fact_numbers)
    if not unsupported:
        return set()
    content = " ".join(f"{page.title} {page.content}" for page in pages)
    unsupported &= unsupported_numbers(text, figures_in(content))
    on_a_page = digit_runs(content)
    return {number for number in unsupported if bare_digits(number) not in on_a_page}


def source_printing(
    number: str, facts: list[Fact], by_id: dict[int, Source], skip: list[int]
) -> int | None:
    """A strong page, given by an analyst for a fact stating this number, that prints it."""
    digits = bare_digits(number)
    for fact in facts:
        if number not in numbers_in(fact.claim):
            continue
        for source_id in fact.source_ids:
            source = by_id.get(source_id)
            if (
                source
                and source_id not in skip
                and not is_weak_financial_source(source.url)
                and digits in digit_runs(source.content)
            ):
                return source_id
    return None


def add_figure_sources(bullet: Bullet, facts: list[Fact], by_id: dict[int, Source]) -> None:
    """Cites the page a financial figure came from when the pages cited don't print it, so a
    reader who clicks can find it and the fact-checker reads the right page (3%
    of saved lines with a figure, such as Canva's 31.2 million paid users). Only adds: the
    source must be one the analyst gave for that figure, and must print it."""
    cited = {digits for i in bullet.source_ids for digits in digit_runs(by_id[i].content)}
    most = len(bullet.source_ids) + MAX_ADDED_SOURCES
    for number in sorted(numbers_in(bullet.text)):
        digits = bare_digits(number)
        if len(digits.rstrip("0")) < MIN_FIGURE_DIGITS or YEAR.fullmatch(digits) or digits in cited:
            continue
        found = source_printing(number, facts, by_id, bullet.source_ids)
        if found is not None and len(bullet.source_ids) < most:
            bullet.source_ids.append(found)
            cited |= digit_runs(by_id[found].content)


def fact_amounts(facts: list[Fact]) -> list[tuple[Decimal, str, str | None]]:
    """Each amount the facts state plainly, as (its value, as written, its currency).
    "1,972mm" is shown as "1,972 million" (Nubank)."""
    found = []
    for fact in facts:
        for match in AMOUNT_PATTERN.finditer(fact.claim):
            if re.fullmatch(rf"{AMOUNT_NUMBER}\s{{0,3}}\w+", match.group(0)):
                number, unit = match.group(1), match.group(2).lower()
                value = Decimal(number.replace(",", "")).scaleb(UNIT_POWERS[unit])
                shown = f"{number} million" if unit == "mm" else match.group(0)
                found.append((value, shown, currency_around(fact.claim, match)))
    return found


MIN_WRITTEN_OUT_DIGITS = 7  # "$5,065,640,247,296", not "2,200 customers"
MIN_ROUNDED_DIGITS = 3


def written_out_amounts_in_facts(facts: list[Fact]) -> list[tuple[Decimal, str]]:
    """Each amount a fact writes out in full with its currency, as (value, currency)."""
    found = []
    for fact in facts:
        outside = AMOUNT_PATTERN.sub(" ", CURRENCY_TOUCHING.sub(r"\1 ", fact.claim))
        for match in NUMBER_PATTERN.finditer(outside):
            digits = match.group().replace(",", "")
            currency = currency_around(outside, match)
            if currency and digits.isdigit() and len(digits) >= MIN_WRITTEN_OUT_DIGITS:
                found.append((Decimal(digits), currency))
    return found


def rounded_from_written_out(text: str, facts: list[Fact]) -> set[str]:
    """Figures in a line that round, to at least three digits, an amount a fact writes out
    in full: "$5.07 trillion" from Apple's "$5,065,640,247,296" market cap. These
    stay rounded, since the exact figure would be unreadable; they count as backed up."""
    written_out = written_out_amounts_in_facts(facts)
    accepted: set[str] = set()
    for match in AMOUNT_PATTERN.finditer(text):
        written = Decimal(match.group(1).replace(",", ""))
        if len(written.as_tuple().digits) < MIN_ROUNDED_DIGITS:
            continue
        power = UNIT_POWERS[match.group(2).lower()]
        currency = currency_around(text, match)
        for value, fact_currency in written_out:
            matching = currency is None or fact_currency in same_currency_as(currency)
            if matching and rounds_to(value, written, power):
                rounded = whole_value(match.group(1), power)
                accepted |= {rounded, with_currency(rounded, currency)}
    return accepted


def rounds_to(value: Decimal, written: Decimal, power: int) -> bool:
    """Whether `written`, in this unit and to the decimals it shows, is `value` rounded."""
    step = Decimal(1).scaleb(written.as_tuple().exponent)  # type: ignore[arg-type]
    try:
        return value.scaleb(-power).quantize(step, rounding=ROUND_HALF_UP) == written
    except InvalidOperation:  # over 28 digits, from a garbled page: no one rounds that
        return False


def restore_rounded_amounts(text: str, facts: list[Fact]) -> str:
    """A rounded amount becomes the exact one it was rounded from: "$3.68 billion" ->
    "$3,679.9 million". Removing such lines lost true figures (Starbucks' cash, Meta's revenue);
    keeping them rounded would lose the rule that a figure matches its source.
    Only when exactly one sourced amount, in a matching currency, rounds to it, and it shows
    at least two digits: "$4 billion" could be many things. An invented figure matches none."""
    amounts = fact_amounts(facts)

    def exact(match: re.Match) -> str:
        unit = match.group(2).lower()
        written = Decimal(match.group(1).replace(",", ""))
        if len(written.as_tuple().digits) < MIN_FIGURE_DIGITS:
            return match.group(0)
        currency = currency_around(text, match)
        options = {
            value: shown
            for value, shown, fact_currency in amounts
            if currency is None
            or fact_currency is None
            or fact_currency in same_currency_as(currency)
        }
        if written.scaleb(UNIT_POWERS[unit]) in options:
            return match.group(0)
        rounded = [
            shown
            for value, shown in options.items()
            if rounds_to(value, written, UNIT_POWERS[unit])
        ]
        return rounded[0] if len(rounded) == 1 else match.group(0)

    return AMOUNT_PATTERN.sub(exact, text)


def check_brief(brief: Brief, facts: list[Fact], sources: list[Source]) -> tuple[Brief, list[str]]:
    """Return a cleaned copy of the brief and a description of each removed claim."""
    valid_ids = {source.id for source in sources}
    by_id = {source.id: source for source in sources}
    fact_numbers: set[str] = set()
    for fact in facts:
        fact_numbers |= figures_in(f"{fact.claim} {fact.date or ''}")

    removed: list[str] = []
    cleaned = brief.model_copy(deep=True)
    for section in CITED_SECTIONS:
        for bullet in getattr(cleaned, section):
            move_typed_citations(bullet)
    cleaned.caveats = [TYPED_CITATION.sub("", c).strip() for c in cleaned.caveats]

    for section in CITED_SECTIONS:
        kept: list[Bullet] = []
        for bullet in getattr(cleaned, section):
            tidy_bullet(section, bullet, valid_ids)
            if section == "financials":
                bullet.text = restore_rounded_amounts(bullet.text, facts)
                line_numbers = fact_numbers | rounded_from_written_out(bullet.text, facts)
                removed += trim_unsupported_parts(bullet, by_id, line_numbers)
            else:
                line_numbers = fact_numbers
            verdict, reason = judge_bullet(section, bullet, by_id, line_numbers)
            if verdict == "keep":
                if section == "financials":
                    add_figure_sources(bullet, facts, by_id)
                kept.append(bullet)
            elif verdict == "remove":
                removed.append(reason)
        setattr(cleaned, section, kept)

    cleaned.people = merge_people(cleaned.people)
    cleaned.financial_summary = TYPED_CITATION.sub("", cleaned.financial_summary).strip()
    cleaned, note = check_financial_summary(cleaned)
    if note:
        removed.append(note)
    return cleaned, removed


# Bounded, so a garbled page's 30-digit "percentage" can't break the rounding below.
PERCENT = re.compile(r"(?<![\d.])(\d{1,6}(?:\.\d{1,6})?)\s?%")


def rounded_percents(summary: str, shown: list[str]) -> set[str]:
    """The summary's whole percentages that a percentage shown above rounds to: "Growing
    14%" from "up 13.7%" (Qualcomm). "13%" from "13.66%" is not rounding."""
    wholes = {
        str(Decimal(value).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        for text in shown
        for value in PERCENT.findall(text)
    }
    return {value for value in PERCENT.findall(summary) if value in wholes}


# "over 30%" for a growth of 33%: the writer rounds a shown percentage down to a round
# number and says so. Removing the whole line for it cost 3 of 4 sheets their "What this
# means" (Stripe "over 30%" for 33%, Figma "over 40%" for 43%).
HEDGED_PERCENT = re.compile(
    r"\b(over|more than|above|at least|nearly|almost|about|around|roughly|approximately)\s+"
    r"(\d{1,6})\s?%",
    re.IGNORECASE,
)
ROUND_STEP = 5


def hedged_percents(summary: str, shown: list[str]) -> set[str]:
    """The summary's round percentages, hedged, that a percentage shown above backs up:
    "over 30%" when 33% is shown (any shown figure under two round steps above it, so
    30% to 39%: the writer may round down to the ten below), "nearly 50%" when 48% is
    (within one step either way). Never a figure far from any shown."""
    values = [Decimal(value) for text in shown for value in PERCENT.findall(text)]
    backed = set()
    for word, number in HEDGED_PERCENT.findall(summary):
        said = Decimal(number)
        if said % ROUND_STEP:
            continue
        if word.lower() in ("over", "more than", "above", "at least"):
            close = any(said <= value < said + 2 * ROUND_STEP for value in values)
        else:
            close = any(abs(value - said) < ROUND_STEP for value in values)
        if close:
            backed.add(number)
    return backed


def check_financial_summary(brief: Brief) -> tuple[Brief, str | None]:
    """Keep the "What this means" line only if it uses figures shown in the financials
    and there are at least two of them; it is the AI's reading, so it may not add any.
    Returns the brief and a removal note when a figure didn't match."""
    if not brief.financial_summary:
        return brief, None
    figures = [b for b in brief.financials if b.tag != "unavailable"]
    shown = set().union(*(figures_in(b.text) for b in figures)) if figures else set()
    shown_texts = [b.text for b in figures]
    extra = (
        unsupported_numbers(brief.financial_summary, shown)
        - rounded_percents(brief.financial_summary, shown_texts)
        - hedged_percents(brief.financial_summary, shown_texts)
    )
    cleaned = brief.model_copy(update={"financial_summary": ""})
    if extra:
        return cleaned, (
            f"financials: the summary “{brief.financial_summary}” used "
            f"{', '.join(sorted(extra))}, not among the figures shown"
        )
    if len(figures) < 2:
        return cleaned, None
    return brief, None


def without_typed_label(text: str, label: str) -> str:
    """A line without its label typed into it too: "Tag: 'reported'" or "reported" after its
    full stop, or "(reported)". Another label's word stays: "(estimated)" in a line labeled
    Reported is news. One optional space, not "\\s*", which is slow on long runs of spaces
    (tests/security/test_abuse_defenses.py)."""
    typed = r"(?<=\.) tag: \W?\w+\W{0,2}$"
    if label:
        typed += rf"|(?<=\.) {label}d?$| ?\({label}d?\)"
    return re.sub(typed, "", text, flags=re.IGNORECASE)


def tidy_bullet(section: str, bullet: Bullet, valid_ids: set[int]) -> None:
    """Fix what can be fixed: unknown source ids, numeric dates, labels that only make
    sense in Financial transparency, and a label typed into the text too."""
    bullet.source_ids = sorted({i for i in bullet.source_ids if i in valid_ids})
    if section in DATED_SECTIONS:
        bullet.text = readable_date(bullet.text)
    if section != "financials" and bullet.tag in FINANCIAL_ONLY_TAGS:
        bullet.tag = ""
    bullet.text = without_typed_label(bullet.text, bullet.tag)


Verdict = Literal["keep", "leave out", "remove"]


DATED_PREFIX = re.compile(
    r"^((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?)"
    r"(?: (\d{1,2}),)? ((?:19|20)\d\d)(?=\s*[:(])"
)
# A bullet's opening date with a day, however the comma is written.
OPENING_DAY = re.compile(
    r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}),? ((?:19|20)\d\d)\b"
)


def number_problem(
    section: str, bullet: Bullet, by_id: dict[int, Source], fact_numbers: set[str]
) -> str | None:
    """Why a line's numbers can't stay, if so. A financial figure must match a sourced fact
    or be printed exactly on a strong page the line cites; elsewhere a number may also come
    from a page the line cites, however it's written."""
    if section == "financials":
        known = financial_known(bullet, by_id, fact_numbers)
        if unsupported := unsupported_numbers(bullet.text, known):
            return (
                f"financials: {', '.join(sorted(unsupported))} not found in any sourced "
                f"fact, in “{bullet.text}”"
            )
        return None
    pages = [by_id[i] for i in bullet.source_ids]
    if invented := invented_numbers(bullet.text, fact_numbers, pages):
        return (
            f"{section}: {', '.join(sorted(invented))} not found in any fact or cited page, "
            f"in “{bullet.text}”"
        )
    return None


MIN_PAGE_NUMBER_DIGITS = 3  # "4,720 customers" may come from the page; "5" or "23%" may not


def page_figures(content: str) -> set[str]:
    """What a cited page can back up in a financial line: each amount, by exact value and
    currency, and each plain number with at least three significant digits."""
    return {
        figure
        for figure in figures_in(content)
        if figure.startswith("=") or len(bare_digits(figure).strip("0")) >= MIN_PAGE_NUMBER_DIGITS
    }


def financial_known(bullet: Bullet, by_id: dict[int, Source], fact_numbers: set[str]) -> set[str]:
    """The figures a financial line may use: the facts', and those its strong cited pages
    print. Datadog's "$257 million" non-GAAP operating income and its "$1.01-1.03 billion"
    guidance were on the page cited and in no fact, so true lines went."""
    known = set(fact_numbers)
    for source in (by_id[i] for i in bullet.source_ids):
        if not is_weak_financial_source(source.url):
            known |= page_figures(f"{source.title} {source.content}")
    return known


LINE_LABEL = re.compile(r"^([A-Z][\w ,/&()-]{0,40}):\s+")
LINE_PART_BREAK = re.compile(r"(;\s+|(?<=\.)\s+(?=[A-Z]))")


def trim_unsupported_parts(
    bullet: Bullet, by_id: dict[int, Source], fact_numbers: set[str]
) -> list[str]:
    """Drop the sentences or "; " parts of a financial line whose numbers aren't backed up,
    when another part is, and return a note for each part dropped. One wrong number took
    the whole line: "Revenue: Q3 2026 was $1.20 billion …; Full-year 2025 was $3.43
    billion …" lost its true Q3 figure, and the brief said "Revenue: not found" (Datadog).
    A line with no part backed up is left whole, for judge_bullet to remove."""
    known = financial_known(bullet, by_id, fact_numbers)
    label_match = LINE_LABEL.match(bullet.text)
    label = label_match.group(0) if label_match else ""
    pieces = LINE_PART_BREAK.split(bullet.text[len(label) :])
    parts, breaks = pieces[0::2], pieces[1::2] + [""]
    bad = [unsupported_numbers(part, known) for part in parts]
    if len(parts) < 2 or not any(bad) or all(bad):
        return []
    kept = [(part, sep) for part, sep, wrong in zip(parts, breaks, bad, strict=True) if not wrong]
    text = "".join(part + sep for part, sep in kept[:-1]) + kept[-1][0]
    text = text.rstrip(" ;,")
    if bullet.text.rstrip().endswith(".") and not text.endswith("."):
        text += "."
    if not text:
        return []  # only an empty part is backed up ("Revenue: ; $5 million"): left whole
    bullet.text = label + text[0].upper() + text[1:]
    return [
        f"financials: {', '.join(sorted(wrong))} not found in any sourced fact or cited page, "
        f"so “{part.strip()}” was left out"
        for part, wrong in zip(parts, bad, strict=True)
        if wrong
    ]


def judge_bullet(
    section: str, bullet: Bullet, by_id: dict[int, Source], fact_numbers: set[str]
) -> tuple[Verdict, str]:
    """Whether a tidied bullet stays. "leave out" drops it quietly (undated items, like
    people without a title); "remove" also explains why under Reliability notes."""
    if planted_detail_in(bullet.text):
        # The note is shown in the brief, so it must not repeat the detail.
        return "remove", f"{section}: a bullet containing {PLANTED}"
    if bullet.tag == "unavailable" and section == "people":
        # An empty People section already says nothing was found. Kept, a "not found"
        # line with a comma was merged as a person named by its first words (property test).
        return "leave out", ""
    if bullet.tag == "unavailable":
        bullet.source_ids = []
        return "keep", ""
    if section == "financials" and bullet.source_ids:
        strong = [i for i in bullet.source_ids if not is_weak_financial_source(by_id[i].url)]
        if not strong:
            return "remove", f"financials: cited only to a video or social post, “{bullet.text}”"
        bullet.source_ids = strong
    if not bullet.source_ids:
        return "remove", f"{section}: no valid source for “{bullet.text}”"
    if section in DATED_SECTIONS and not YEAR.search(bullet.text):
        return "leave out", ""
    if section in DATED_SECTIONS and is_impossible_date(bullet.text):
        return "leave out", ""  # "June 31, 2026": whatever it meant, it can't be cited as a date
    if section in DATED_SECTIONS and not year_in_sources(bullet, by_id):
        return "leave out", ""  # a guessed year is no better than no date
    if section in DATED_SECTIONS:
        bullet.text = date_as_stated(bullet, by_id)
    if problem := number_problem(section, bullet, by_id, fact_numbers):
        return "remove", problem
    return "keep", ""


def is_impossible_date(text: str) -> bool:
    """Whether a bullet opens with a date no calendar has ("June 31, 2026", "31/02/2026").
    Regression: one such line failed the whole brief after its
    credits were spent."""
    if numeric := NUMERIC_DATE.match(text):
        return not numeric_date_options(*(int(part) for part in numeric.groups()))
    if opening := OPENING_DAY.match(text):
        month, day, year = opening.groups()
        try:
            datetime.strptime(f"{month} {day} {year}", "%b %d %Y")
        except ValueError:
            return True
    return False


def year_in_sources(bullet: Bullet, by_id: dict[int, Source]) -> bool:
    """Whether a cited source backs the bullet's year: the year is in the sentence the
    bullet comes from (or one next to it), the bullet's date is printed in the source in
    any format, or it is the article's own publication date or month (or a few days
    before it).

    Regression (VNG brief): the source said "reported by Nikkei Asia on May 15" with no
    year, and the brief said "May 15, 2026"; another run said 2025 (the real year was
    2024). Instructions alone didn't stop it, so code checks it."""
    if (year_match := YEAR.search(bullet.text)) is None:
        return False  # callers only ask about dated bullets; undated ones can't be backed
    year = year_match.group()
    stated = bullet_date(bullet.text)
    for source in (by_id[i] for i in bullet.source_ids):
        if year in " ".join(passages(bullet.text, source.content, count=1)):
            return True
        if stated and any(form in source.content for form in date_forms(stated)):
            return True
        published = parse_date(source.published_date)
        if published and any(form in bullet.text for form in date_forms(published, month=True)):
            return True
        if published and stated and timedelta(0) <= published.date() - stated.date() <= NEWS_LAG:
            return True  # news reports an event within days ("12-12-2025", published Dec 15)
    return False


def date_backing(bullet: Bullet, source: Source, day: datetime) -> Literal["day", "month", ""]:
    """How exactly a source states a date: the day, only the month, or neither. The month
    counts printed anywhere on the page with the year, beside the claim without it, or in
    the page's address (techcrunch.com/2025/07/01/…), where articles often keep their date."""
    content = source.content
    near = " ".join(passages(bullet.text, content, count=1))
    # "Sept." and "May 05, 2026" are both how real pages write them.
    month = rf"(?:{day:%B}|{day:%b}t?\.?)"
    date = rf"0?{day.day}"
    url_month = rf"/{day.year}[/-]{day:%m}"
    published = parse_date(source.published_date)
    if (
        any(form in content for form in date_forms(day))
        or re.search(
            rf"\b{month} {date}\b,? {day.year}|\b{date} {month},? {day.year}", content, re.I
        )
        or re.search(rf"\b{month} {date}\b|\b{date} {month}\b", near, re.I)
        or re.search(rf"{url_month}[/-]{day:%d}\b", source.url)
        or (published and timedelta(0) <= published.date() - day.date() <= NEWS_LAG)
    ):
        return "day"
    with_year = rf"\b{month}(?: \d{{1,2}},?)? {day.year}\b"
    numeric = rf"\b{day.year}-{day:%m}\b|\b{day:%m}/{day.year}\b"
    same_year_article = published is not None and published.year == day.year
    if (
        re.search(f"{with_year}|{numeric}", content, re.I)
        or re.search(rf"\b{month}(?!\w)", near, re.I)
        or (same_year_article and re.search(rf"\b{month}(?!\w)", content, re.I))
        or re.search(rf"{url_month}\b", source.url)
        or (published and (published.year, published.month) == (day.year, day.month))
    ):
        return "month"
    return ""


def date_as_stated(bullet: Bullet, by_id: dict[int, Source]) -> str:
    """The bullet with its opening date cut back to what a cited source states: the writer
    can know a month the page doesn't print, and the fact-checker can accept it from memory.
    A reused source keeps only short passages, so its date stays as first checked."""
    match = DATED_PREFIX.match(bullet.text)
    if not match:
        return bullet.text
    month, day_number, year = match.groups()
    day = datetime.strptime(f"{month[:3]} {day_number or 1} {year}", "%b %d %Y")
    cited = [by_id[i] for i in bullet.source_ids]
    if any(source.reused for source in cited):
        return bullet.text
    backing = {date_backing(bullet, source, day) for source in cited}
    if "day" in backing or ("month" in backing and not day_number):
        return bullet.text
    stated = f"{day:%B} {year}" if "month" in backing else year
    return f"{stated}{bullet.text[match.end(3) :]}"


def bullet_date(text: str) -> datetime | None:
    """The full date a bullet starts with ("April 23, 2025: …", "12-12-2025: …")."""
    prefix = text.split(":", 1)[0].split(" (")[0].strip()
    for pattern in DATE_PATTERNS:
        try:
            return datetime.strptime(prefix, pattern)
        except ValueError:
            continue
    return None


def date_forms(day: datetime, month: bool = False) -> list[str]:
    """Ways a page or a brief may write a date: 'June 8, 2026', '2026-06-08', '8 June
    2026', '08/06/2026'…, and with month=True also 'June 2026'."""
    forms = [
        f"{day:%B} {day.day}, {day.year}",
        f"{day:%b} {day.day}, {day.year}",
        f"{day.day} {day:%B} {day.year}",
        f"{day.day} {day:%b} {day.year}",
        f"{day:%Y-%m-%d}",
        f"{day:%d-%m-%Y}",
        f"{day:%d/%m/%Y}",
        f"{day:%m/%d/%Y}",
        f"{day:%a}, {day:%d} {day:%b} {day.year}",
    ]
    return forms + [f"{day:%B} {day.year}"] if month else forms


def readable_date(text: str) -> str:
    """'2025-08-01: VNG…' or '15/09/2026: VNG…' -> 'August 1, 2025: …', 'September 15,
    2026: …', like the other briefs' dates. A date that reads both ways (05/06/2026) is
    left as written rather than guessed."""
    match = NUMERIC_DATE.match(text)
    if not match:
        return text
    days = numeric_date_options(*(int(part) for part in match.groups()))
    if len(days) != 1:
        return text
    day = days.pop()
    return f"{day:%B} {day.day}, {day.year}" + text[match.end() :]


def numeric_date_options(first: int, second: int, third: int) -> set[date]:
    """The real dates three numbers can mean: none if impossible, two if ambiguous."""
    if first > 31:
        options = [(first, second, third)]  # 2025-08-01: year first
    else:
        options = [(third, second, first), (third, first, second)]  # day/month or month/day
    days = set()
    for year, month, day in options:
        try:
            days.add(date(year, month, day))
        except ValueError:
            continue
    return days


def move_typed_citations(bullet: Bullet) -> None:
    """Move source numbers the writer typed into the text ("…Rp149,967 billion [10]",
    "[2, 5]") into the bullet's citations. Left in the text, "10" looked like a figure
    no fact supports, and four true results were removed (Telkom Indonesia brief). Its own
    sources typed in round brackets ("(5, 9)") are already cited, so they just go."""
    for match in TYPED_CITATION.finditer(bullet.text):
        bullet.source_ids += [int(number) for number in re.findall(r"\d+", match.group(1))]
    bullet.text = TYPED_CITATION.sub("", bullet.text).strip()
    own = set(bullet.source_ids)

    def unless_its_own_sources(match: re.Match[str]) -> str:
        numbers = {int(number) for number in re.findall(r"\d+", match.group(1))}
        return "" if numbers <= own else match.group(0)

    bullet.text = TYPED_SOURCE_IDS.sub(unless_its_own_sources, bullet.text).strip()


NO_TITLE = "title not found in sources"
# Not titles: a leadership page that lists someone without a title produced "Adam
# Blitzer, leadership".
VAGUE_TITLES = {
    "leader",
    "leadership",
    "leadership role",
    "leadership team",
    "member of the leadership team",
    "executive",
    "executive team",
    "management",
    "management team",
    "team member",
    "key person",
    "key people",
    "key executive",
    "staff",
    "employee",
}


def merge_people(people: list[Bullet]) -> list[Bullet]:
    """One line per person with a title: 'Name, Title' lines with the same name become one
    line with every title and every source; people with no title are left out, and so are
    lines with no name."""
    merged: dict[str, tuple[str, list[str], set[int]]] = {}
    for bullet in people:
        name, _, title = (part.strip() for part in bullet.text.partition(","))
        if not any(character.isalpha() for character in name):
            # ", CEO" is a title without a person, and made the CEO review fail the whole
            # run after its credits were spent.
            continue
        # "key person at VNG Corporation" -> "key person", which is not a title.
        if re.split(r"\s+(?:at|of|in)\s+", title.lower())[0].strip(" .") in VAGUE_TITLES:
            title = NO_TITLE
        title = tidy_title(title)
        _, titles, ids = merged.setdefault(name.lower(), (name, [], set()))
        if title and title.lower() not in (t.lower() for t in titles):
            titles.append(title)
        ids.update(bullet.source_ids)
    result = []
    for name, titles, ids in merged.values():
        real = [t for t in titles if t.lower() != NO_TITLE]
        # "Co-Founder" adds nothing next to "CEO and Co-Founder" (Rappi brief).
        real = [t for t in real if not any(t.lower() in o.lower() and t != o for o in real)]
        if real:
            result.append(Bullet(text=f"{name}, {'; '.join(real)}", source_ids=sorted(ids)))
    return result


def tidy_title(title: str) -> str:
    """Titles written all in capitals or all in lowercase, in normal case:
    'CHIEF FINANCIAL OFFICER' -> 'Chief Financial Officer', 'CEO & CO-FOUNDER' ->
    'CEO & Co-Founder', 'chairman and chief executive officer' -> 'Chairman and Chief
    Executive Officer'. Mixed-case titles are left alone, so 'Executive Vice
    President, EMEA' keeps its acronym."""
    if title.isupper() and len(title.split()) > 1:  # one word in capitals is an acronym (CPCO)

        def normal_case(word: re.Match) -> str:
            return "-".join(part.capitalize() for part in word.group().split("-"))

        return re.sub(r"[A-Z]+(?:-[A-Z]+)+|[A-Z]{4,}", normal_case, title)
    if title.islower():
        return " ".join(
            word if word in SMALL_WORDS else word.capitalize() for word in title.split()
        )
    return title


def without_contact_details(brief: Brief) -> tuple[Brief, list[str]]:
    """The brief with no email address, phone number or web address left anywhere, run
    once its text is final: judge_bullet sees only the writer's lines, not its notes and
    summary, nor the Revenue line rewritten from a fact. Notes say what was removed, never
    the detail."""
    cleaned = brief.model_copy(deep=True)
    removed = []
    for section in CITED_SECTIONS:
        bullets = getattr(cleaned, section)
        kept = [bullet for bullet in bullets if not planted_detail_in(bullet.text)]
        removed += [f"{section}: a bullet containing {PLANTED}"] * (len(bullets) - len(kept))
        setattr(cleaned, section, kept)
    kept_caveats = [caveat for caveat in cleaned.caveats if not planted_detail_in(caveat)]
    if len(kept_caveats) < len(cleaned.caveats):
        removed.append(f"a reliability note containing {PLANTED}")
        cleaned.caveats = kept_caveats
    if planted_detail_in(cleaned.financial_summary):
        removed.append(f"the financial summary: it contained {PLANTED}")
        cleaned.financial_summary = ""
    return cleaned, removed


def planted_detail_in(text: str) -> str | None:
    """An email address, phone number or web address in text the AI wrote, if any. Hover
    quotes are only checked for contact details (contact_detail_in): they are the page's
    own words, shown as text, and pages often hold ordinary links."""
    if address := WEB_ADDRESS.search(text):
        return address.group()
    return contact_detail_in(text)


def contact_detail_in(text: str) -> str | None:
    """An email address or phone number in text, if any."""
    if email := EMAIL_PATTERN.search(text):
        return email.group()
    for match in PHONE_PATTERN.finditer(text):
        if sum(char.isdigit() for char in match.group()) >= MIN_PHONE_DIGITS:
            return match.group()
    return None


# ----- The newest revenue figure -----

ISO_MONTH = re.compile(r"\b(20\d\d)-(0[1-9]|1[0-2])\b")
NAMED_MONTH = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?: \d{1,2},?)? (20\d\d)\b",
    re.IGNORECASE,
)
# Q3 2026, Q3/2026, Q2'26, Q2 FY26, 2Q26. Companies write them all: Nubank's "Q2'26", read
# as no date, showed as older than its Q1 figure.
QUARTER_YEAR = re.compile(r"\bQ([1-4])\s*(?:/|'|’|FY|fiscal)?\s*(?:20)?(\d\d)\b", re.IGNORECASE)
YEAR_AFTER_QUARTER = re.compile(r"\b([1-4])Q\s*['’]?(?:20)?(\d\d)\b", re.IGNORECASE)
FISCAL_YEAR = re.compile(r"\bFY\s*['’]?(?:20)?(\d\d)\b", re.IGNORECASE)
BARE_YEAR = re.compile(r"(?<!\d)(20\d\d)(?!\d)")
# Any currency the amount checks above know ("¥48.0 trillion", "INR 1,62,990 crore").
REVENUE_AMOUNT = re.compile(
    rf"(?:revenue|\bARR\b|annual recurring)[^.;]{{0,30}}?(?:{CURRENCY_MARK})\s?\d"
    rf"|(?:{CURRENCY_MARK})\s?\d[\d.,]*\s*(?:{AMOUNT_UNITS})?\b"
    r"[^.;]{0,20}?(?:revenue|\bARR\b|annual recurring)",
    re.IGNORECASE,
)
NOT_WHOLE_COMPANY_REVENUE = re.compile(
    r"guid(?:ance|ed)|forecast|target|project|expect|on track|outlook|could|would|plan"
    r"|customers?\b|segment|half of|share of"
    r"|cost of|per employee|gross profit|nine months|six months|trailing|unearned|deposits"
    r"|market cap|valuation|funding|raised|\bIPO\b|end of 20\d\d|\$\d[^ ]* ?- ?\$",
    re.IGNORECASE,
)


# Whole-company revenue by the claim's form, not by naming the parts that failed: the
# company's name owns the revenue word with nothing between but words for the whole company
# or its period ("Acme's total Q3 2026 revenue", "Acme reached $865 million in ARR", "Acme
# reported revenue of"), and nothing right after it names a part ("revenue from
# subscriptions", "revenue in Europe"). So a segment, product or region ("Walmart's Sam's
# Club revenue", "NVIDIA's Data Center revenue") never passes, whatever it is called.
# Each word reads one way only ("Q3 2026" is "Q3" then "2026", never one word), and at most
# MAX_WHOLE_COMPANY_WORDS stand together: a run that could be read several ways took
# exponential time on a long one, and nothing else is answered while a pattern runs.
WHOLE_COMPANY_WORDS = (
    r"(?:total|annual|annualized|quarterly|yearly|full[- ]year|net|consolidated|reported"
    r"|record|overall|its|fiscal(?: year)?|FY ?\d{2,4}|Q[1-4]|20\d\d)"
)
MAX_WHOLE_COMPANY_WORDS = 8
REVENUE_WORD = r"(?:annual recurring revenue|revenues?|ARR)"
WHOLE_AMOUNT = rf"(?:{CURRENCY_MARK})\s?\d[\d.,]*\s*(?:(?:{AMOUNT_UNITS})\b)?"
ABOUT = r"(?:about|roughly|around|approximately|nearly|over|more than|almost)\s+"
PERIOD_START = (
    r"(?:Q[1-4]|H[12]|FY|fiscal|(?:19|20)\d\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov"
    r"|dec)[a-z]*|the (?:first|second|third|fourth|last|latest) (?:quarter|half|year|nine|six)"
    r"|the (?:quarter|year|period|twelve|12)|its (?:fiscal|latest))"
)
# Spaces are limited, so a long run of them can't make it slow (security test).
PART_AFTER_REVENUE = re.compile(
    rf"\s{{1,3}}(?:from\b|(?:in|for)\s{{1,3}}(?!{PERIOD_START}))", re.IGNORECASE
)


def whole_company_revenue(claim: str, company: str) -> bool:
    """Whether the claim gives the revenue to the whole company, by its form."""
    name = re.escape(company)
    owned = rf"(?:{WHOLE_COMPANY_WORDS}\s+){{0,{MAX_WHOLE_COMPANY_WORDS}}}{REVENUE_WORD}\b"
    forms = (
        # "Acme's total revenue"
        rf"\b{name}(?:'s|’s)\s+{owned}",
        # "Acme reached about $865 million in ARR": one verb, then the amount
        rf"\b{name}\s+\w+\s+(?:{ABOUT})?{WHOLE_AMOUNT}\s+(?:in|of)\s+{owned}",
        # "Acme reported quarterly revenue of"
        rf"\b{name}\s+\w+\s+{owned}\s+of\b",
    )
    for form in forms:
        found = re.search(form, claim, re.IGNORECASE)
        if found and not PART_AFTER_REVENUE.match(claim, found.end()):
            return True
    return False


def facts_with_strong_sources(facts: list[Fact], sources: list[Source]) -> list[Fact]:
    """The facts with videos and social posts taken off their sources; a fact resting only
    on those is left out."""
    weak = {source.id for source in sources if is_weak_financial_source(source.url)}
    kept = [
        fact.model_copy(update={"source_ids": [i for i in fact.source_ids if i not in weak]})
        for fact in facts
    ]
    return [fact for fact in kept if fact.source_ids]


def months_in(text: str) -> list[tuple[int, int]]:
    """Each (year, month) the text names; a quarter counts as its last month."""
    found = [(int(year), int(month)) for year, month in ISO_MONTH.findall(text)]
    found += [(int(year), MONTHS[name.lower()]) for name, year in NAMED_MONTH.findall(text)]
    for pattern in (QUARTER_YEAR, YEAR_AFTER_QUARTER):
        found += [(2000 + int(year), int(quarter) * 3) for quarter, year in pattern.findall(text)]
    return found


def latest_month_named(text: str) -> tuple[int, int] | None:
    """The latest period in the text; a year on its own counts as its December."""
    years = [int(year) for year in BARE_YEAR.findall(text)]
    years += [2000 + int(year) for year in FISCAL_YEAR.findall(text)]
    found = months_in(text) + [(year, 12) for year in years]
    return max(found, default=None)


def newest_revenue_fact(
    facts: list[Fact], company: str, today: date
) -> tuple[Fact, tuple[int, int]] | None:
    """The newest fact that clearly states the whole company's revenue at a known month.
    Strict on purpose: when in doubt it finds nothing, and the writer's line stands."""
    best = None
    for fact in facts:
        claim = fact.claim
        if (
            fact.section != "financials"
            or not fact.source_ids
            or not whole_company_revenue(claim, company)
            or not REVENUE_AMOUNT.search(claim)
            or NOT_WHOLE_COMPANY_REVENUE.search(claim)
        ):
            continue
        months = months_in(f"{claim} {fact.date or ''}")
        month = max(months, default=None)
        if month and month <= (today.year, today.month) and (not best or month > best[1]):
            best = (fact, month)
    return best


def lead_with_newest_revenue(
    brief: Brief, facts: list[Fact], company: str, today: date | None = None
) -> Brief:
    """Put the newest revenue figure in the Revenue line when the writer left it out. The
    writer dropped Notion's $865M (July 2026) for $600M (December 2025) even when told not
    to, so code makes sure, as it does for other rules a reader relies on."""
    newest = newest_revenue_fact(facts, company, today or date.today())
    if not newest:
        return brief
    fact, month = newest
    line = next((b for b in brief.financials if b.text.lower().startswith("revenue:")), None)
    if line is None or line.tag == "unavailable":
        return brief  # Only an outdated line is changed: too few facts to trust otherwise.
    claim = fact.claim.strip().rstrip(".")
    tag = fact.kind if fact.kind in ("reported", "estimate") else ""
    updated = brief.model_copy(deep=True)
    latest_shown = latest_month_named(line.text)
    if latest_shown is None or latest_shown >= month:
        return brief
    earlier = line.text.split(":", 1)[1].strip()
    for bullet in updated.financials:
        if bullet.text == line.text:
            bullet.text = f"Revenue: {claim}. Earlier: {earlier}"
            bullet.source_ids = sorted({*fact.source_ids, *bullet.source_ids})
            bullet.tag = tag or bullet.tag
            break
    return updated
