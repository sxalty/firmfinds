"""What changed since the last brief on a company, like a git diff: lines added in green
(+), lines removed or replaced in red (-). 2026-10-28.

"Changed" means happened since the last brief. Two briefs made the same day from the same
facts differ a lot in wording, chosen periods, and which old items they mention, so a
plain text diff listed dozens of "changes" that weren't. Code decides, never the AI:
    Financial transparency  a line whose newest period (quarter, year, "as of" date) is
                            later than the old line's: new results, not new wording
    Developments, deals     items dated after the last brief
    People to know          leaders (chiefs, founders, presidents) who joined, left, or
                            changed title, comparing names without accents or "Dr." and
                            titles by meaning ("CEO" = "Chief Executive Officer")
TL;DR, growth, and questions are reworded on every run and aren't compared.
"""

import re
import unicodedata
from calendar import monthrange
from datetime import date, datetime

from firmfinds.core.chunks import tokens
from firmfinds.research.render import UNCONFIRMED_MARK, section_bullets

LABEL = re.compile(r"^\*\*[^*]+:\*\*\s*")  # "**Reported:** "
CITATIONS = re.compile(r"(?:\s*\[\d+\])+\s*$")
CONTACT = re.compile(r"\s*·\s*Email:.*$")
MONTHS = {
    m: n
    for n, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DAY_MONTH_YEAR = re.compile(rf"\b(\d{{1,2}}) {MONTH},? (20\d\d)\b", re.IGNORECASE)
MONTH_DAY_YEAR = re.compile(rf"\b{MONTH} (\d{{1,2}}),? (20\d\d)\b", re.IGNORECASE)
MONTH_YEAR = re.compile(rf"\b{MONTH},? (20\d\d)\b", re.IGNORECASE)
QUARTER = re.compile(r"\bQ([1-4]) (?:FY ?)?(20\d\d)\b", re.IGNORECASE)
FULL_YEAR = re.compile(r"\b(?:fiscal(?: year)?|full[- ]year|FY) ?(20\d\d)\b", re.IGNORECASE)
# Not vice presidents: "Senior Vice President" is not a leader of the company.
LEADER = re.compile(
    r"chief|\bc[a-z]o\b|founder|(?<!vice )president|managing director", re.IGNORECASE
)


def without_mark(bullet: str) -> str:
    return bullet.replace(f" **{UNCONFIRMED_MARK}**", "").strip()


def bullets(markdown: str) -> dict[str, list[str]]:
    """Each section's bullets as plain text: no labels, citations, or contact details."""
    return {
        section: [
            CONTACT.sub("", CITATIONS.sub("", LABEL.sub("", without_mark(b)))).strip()
            for b in found
        ]
        for section, found in section_bullets(markdown).items()
    }


def month_end(year: int, month: int) -> date:
    return date(year, month, monthrange(year, month)[1])


def latest_date(text: str, periods: bool = True, month_start: bool = False) -> date | None:
    """The newest date a line speaks of: an exact day, the end of a month (its start with
    `month_start`), and (unless `periods` is off) the end of a quarter or fiscal year
    (taken as a calendar year)."""
    found: list[date] = []

    def take_day(year: str, month: str, day: str) -> bool:
        """Note a date, if it's a real one. Regression (test suite, 2026-11-06): "June 31,
        2026", or "$4.75 Jun 2026" read as day 75, lost the whole brief."""
        try:
            found.append(date(int(year), MONTHS[month.lower()], int(day)))
        except ValueError:
            return False
        return True

    def day_first(match: re.Match) -> str:
        day, month, year = match.groups()
        return "" if take_day(year, month, day) else f" {month} {year}"

    def month_first(match: re.Match) -> str:
        month, day, year = match.groups()
        take_day(year, month, day)
        return ""

    # "8 October 2026" must not also count as "October 2026", the end of the month.
    rest = MONTH_DAY_YEAR.sub(month_first, DAY_MONTH_YEAR.sub(day_first, text))
    for month, year in MONTH_YEAR.findall(rest):
        month_number = MONTHS[month.lower()]
        if month_start:
            found.append(date(int(year), month_number, 1))
        else:
            found.append(month_end(int(year), month_number))
    if periods:
        for quarter, year in QUARTER.findall(text):
            found.append(month_end(int(year), int(quarter) * 3))
        for year in FULL_YEAR.findall(text):
            found.append(date(int(year), 12, 31))
    return max(found, default=None)


def reported_on(line: str) -> date | None:
    """When a line's figures are from: the newest period for results, but for guidance
    the date it was given, since "guidance for fiscal year 2026" is not news from
    December 2026."""
    return latest_date(line, periods=label_of(line) != "outlook")


def label_of(line: str) -> str:
    return line.partition(":")[0].strip().lower()


def not_found(line: str) -> bool:
    return "not found in the sources" in line.lower()


def financial_changes(old: list[str], new: list[str], since: date) -> list[dict]:
    before = {label_of(line): line for line in old if not not_found(line)}
    lines: list[dict] = []
    for line in new:
        previous = before.get(label_of(line))
        newest = reported_on(line)
        if not_found(line) or newest is None:
            continue
        if previous is None:
            if newest > since:
                lines.append(added(line))
        elif (old_newest := reported_on(previous)) is None or newest > old_newest:
            lines += [removed(previous), added(line)]
    return lines


def dated_items(old: list[str], new: list[str], since: date) -> list[dict]:
    """Items that happened after the last brief. A month without a day counts only once
    the whole month is after it, so "October 2026" isn't new on October 28."""
    return [added(line) for line in new if (when := item_date(line)) and when > since]


def item_date(line: str) -> date | None:
    """When a dated item happened: the date it starts with ("June 2026: …"), a month
    counting from its first day."""
    return latest_date(line.partition(":")[0], month_start=True)


def plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


# Words most titles share; "Chief Financial" and "Chief Operating" differ in the others.
GENERIC_TITLE_WORDS = {"chief", "officer", "and", "of", "co", "the", "senior", "head", "global"}


def person(line: str) -> tuple[str, set[str]]:
    """(name without accents or "Dr.", the title's distinctive words, with CEO = Chief
    Executive Officer)."""
    name, _, title = line.partition(",")
    name = re.sub(r"^(dr|mr|ms|mrs)\.?\s+", "", plain(name).strip())
    words = set(tokens(plain(title).replace("&", " and ").replace("-", " ")))
    return name, words - GENERIC_TITLE_WORDS


def same_title(first: set[str], second: set[str]) -> bool:
    if not first or not second:
        return first == second
    return len(first & second) / min(len(first), len(second)) >= 0.6


def people_changes(old: list[str], new: list[str], since: date) -> list[dict]:
    leaders = [line for line in new if LEADER.search(line.partition(",")[2])]
    before_leaders = [line for line in old if LEADER.search(line.partition(",")[2])]
    before = {person(line)[0]: line for line in old}
    now = {person(line)[0]: line for line in new}
    lines: list[dict] = []
    for line in leaders:
        name, title = person(line)
        if name not in before:
            lines.append(added(line))
        elif not same_title(person(before[name])[1], title):
            lines += [removed(before[name]), added(line)]
    lines += [removed(line) for line in before_leaders if person(line)[0] not in now]
    return lines


def added(text: str) -> dict:
    return {"kind": "added", "text": text}


def removed(text: str) -> dict:
    return {"kind": "removed", "text": text}


COMPARED = {
    "Financial transparency": financial_changes,
    "Recent developments": dated_items,
    "Past business deals": dated_items,
    "People to know": people_changes,
}


def changes_since(old_markdown: str, new_markdown: str, since: datetime) -> list[dict]:
    """[{"title": section, "lines": [{"kind": "added" | "removed", "text": ...}]}], only
    for sections with a change since the last brief (saved at `since`); empty if none."""
    old, new = bullets(old_markdown), bullets(new_markdown)
    sections = []
    for title, compare in COMPARED.items():
        if lines := compare(old.get(title, []), new.get(title, []), since.date()):
            sections.append({"title": title, "lines": lines})
    return sections
