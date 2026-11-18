"""Dates in a brief's lines: the newest date a line speaks of ("June 3, 2026", "Q2 2026",
"fiscal 2025"), and when a dated news item happened. Prep sheets keep their news in date
order with these (prep/pack.py). Until 2026-11-17 they also marked what changed since a
company's last brief, a feature of the old site's Research tool (archive/old-tools branch).
"""

import re
from calendar import monthrange
from datetime import date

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


def item_date(line: str) -> date | None:
    """When a dated item happened: the date it starts with ("June 2026: …"), a month
    counting from its first day."""
    return latest_date(line.partition(":")[0], month_start=True)
