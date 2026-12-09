"""Asking a careers board for one job posting: the public JSON that Greenhouse, Lever,
Ashby, SmartRecruiters and Workday publish (Ashby a whole board at once), read with no
signup or key.
prep/posting.py reads each board's answer; the helpers here tell what its pay is per.

Only fixed https addresses are opened, built from parts of the posting's own link, and only
on the public internet, redirects included, within a time limit (discovery/websites.py,
visit).
"""

import json
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, Literal

from firmfinds.discovery.websites import ROBOT_USER_AGENT as USER_AGENT
from firmfinds.discovery.websites import visit

# What a posting's pay is stated per (prep/posting.py). "two weeks" and "half month" are
# bi-weekly and semi-monthly pay, not "a week" and "a month".
PayPeriod = Literal["year", "month", "half month", "two weeks", "week", "day", "hour"]
# A large company's careers page with descriptions is ~6 MB; OpenAI's was 14.5 MB of text
# and 46 MB in memory.
MAX_RESPONSE_BYTES = 20_000_000
# Board answers read at once, and how long another waits its turn. Ashby's is a whole
# board, so ten lookups at once of OpenAI's (anyone can ask, with a made-up id) would
# outgrow the server's 512 MB. One that can't wait reads the posting's page instead.
BOARDS_AT_ONCE = threading.BoundedSemaphore(2)
BOARD_WAIT_SECONDS = 20
# Greenhouse states no pay period of its own, only a title for the range ("SF Bay Area
# Hourly Rate") that many leave plain. No yearly pay is under MIN_YEARLY_PAY. A plain range
# under that is hourly only if its text says so and it could be an hourly rate: some boards
# give yearly pay in thousands ("255.6" for an engineer), whatever their text mentions.
MIN_YEARLY_PAY = 1000
MIN_HOURLY_PAY, MAX_HOURLY_PAY = 5, 150
YEARLY_WORDS = re.compile(r"\b(annual|annually|year|yearly|salary)\b", re.IGNORECASE)
HOURLY_WORDS = re.compile(r"\b(hour|hourly)\b", re.IGNORECASE)
PAY_PERIODS: dict[str, PayPeriod] = {
    "hour": "hour",
    "hourly": "hour",
    "day": "day",
    "daily": "day",
    "week": "week",
    "weekly": "week",
    "month": "month",
    "monthly": "month",
    "year": "year",
    "yearly": "year",
    "annual": "year",
    "annually": "year",
}

FetchJson = Callable[[str], Any]


class BoardUnavailable(Exception):
    """A careers board couldn't be asked, or its answer couldn't be read: the posting's own
    page is read instead (prep/posting.py), unless the posting is gone (PostingGone)."""


class PostingGone(BoardUnavailable):
    """The board answered that it has no such job (404 or 410): closed, removed, or never
    there."""


# ----- Asking a source -----


def fetch_json(url: str) -> Any:
    """The JSON at a careers board's fixed address."""
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}
    )
    if not BOARDS_AT_ONCE.acquire(timeout=BOARD_WAIT_SECONDS):
        raise BoardUnavailable(url)
    try:
        # As every page FirmFinds reads: plain urllib follows a redirect anywhere, plain
        # http and this network included, and an answer sent slowly would hold the run for
        # as long as it lasted.
        _, answer = visit(request, MAX_RESPONSE_BYTES)
        return json.loads(answer)
    except urllib.error.HTTPError as error:
        if error.code in (404, 410):
            raise PostingGone(url) from error
        raise BoardUnavailable(url) from error
    except (OSError, ValueError) as error:
        raise BoardUnavailable(url) from error
    finally:
        BOARDS_AT_ONCE.release()


# ----- What a board's pay is per -----


# Pay every two weeks and twice a month, however a board or a posting writes them.
TWO_WEEKS = re.compile(r"\bbi[\s-]?week\w*|\bfortnight\w*|\bevery (?:two|2) weeks?\b")
HALF_MONTH = re.compile(r"\bsemi[\s-]?month\w*|\btwice (?:a |per )?month\b")


def pay_period(words: Any) -> PayPeriod | None:
    """The period words name, "1 HOUR" and "per-hour-wage" included, or every two weeks
    ("bi-week-salary") or twice a month; None when they name none, or another multiple of
    one ("bi-monthly", "semi-annual", "2 WEEK") that a card can't say simply."""
    said = str(words).lower()
    if TWO_WEEKS.search(said):
        return "two weeks"
    if HALF_MONTH.search(said):
        return "half month"
    if re.search(r"\b(?:bi|semi)\b|\b[2-9]\d* ", said):
        return None
    return next(
        (PAY_PERIODS[word] for word in re.findall(r"[a-z]+", said) if word in PAY_PERIODS), None
    )


def greenhouse_pay_period(pay: dict) -> PayPeriod | None:
    """What a Greenhouse range is per, or None when it can't be told, so it isn't shown:
    "$54-$60" an hour could otherwise show as a yearly salary."""
    title = text(pay.get("title"))
    amounts = [cents(pay.get("min_cents")), cents(pay.get("max_cents"))]
    stated = [amount for amount in amounts if amount is not None]
    if not stated:
        return None
    named = pay_period(title)
    highest = max(stated)
    if named == "hour" and highest >= MIN_YEARLY_PAY:
        return None  # Databricks' "Hourly Rate" of $305,900: one of the two is wrong
    if named and named != "year":
        return named
    if highest >= MIN_YEARLY_PAY:
        return "year"
    says_hourly = HOURLY_WORDS.search(text(pay.get("blurb"))) and not YEARLY_WORDS.search(title)
    return "hour" if says_hourly and MIN_HOURLY_PAY <= highest <= MAX_HOURLY_PAY else None


def ashby_salaries(compensation: dict) -> list[dict]:
    """Each tier's salary whose period a card can state (a tier per zone or level)."""
    return [
        part
        for tier in compensation.get("compensationTiers") or []
        for part in tier.get("components") or []
        if part.get("compensationType") == "Salary" and pay_period(part.get("interval"))
    ]


# ----- Small helpers -----


def text(value: Any) -> str:
    return " ".join(str(value or "").split())


def number(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def cents(value: Any) -> float | None:
    amount = number(value)
    return amount / 100 if amount is not None else None
