"""Reading a job posting from a company's own careers page (prep/posting.py): the JSON
that Greenhouse, Lever, Ashby and SmartRecruiters publish for each job, read with no
signup or key (checked 2026-10-26), and its pay. Answers are kept for 30 minutes, so a
sheet built again soon after asks nothing twice. The company's other open roles, listed
on prep sheets until 2026-11-19, and the old site's Find jobs (archive/old-tools branch)
were read from here too.

Only fixed https addresses are opened, built from parts of the posting's own link, and only
on the public internet, redirects included (discovery/websites.py, open_public_page).
"""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any, Literal

from firmfinds.discovery.websites import ROBOT_USER_AGENT as USER_AGENT
from firmfinds.discovery.websites import open_public_page

# What a posting's pay is stated per (prep/posting.py). "two weeks" and "half month" are
# bi-weekly and semi-monthly pay, read as "a week" and "a month" until 2026-11-21.
PayPeriod = Literal["year", "month", "half month", "two weeks", "week", "day", "hour"]
TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 20_000_000  # a large company's careers page with descriptions is ~6 MB
CACHE_SECONDS = 30 * 60
MAX_CACHED = 300
# Of the answers' JSON text; in memory they take about 3 times that (measured 2026-11-06:
# OpenAI's careers page is 14.5 MB of text and 46 MB in memory). Without this limit, about
# 30 careers pages could fill the free server's 512 MB.
MAX_CACHED_BYTES = 20_000_000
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
UNREACHABLE = "Couldn't reach the job listings right now. Please try again in a minute."

FetchJson = Callable[..., Any]  # (url) for a GET, (url, body) for a POST of JSON


class JobSearchUnavailable(Exception):
    """A job source couldn't be asked; the message says why, in plain words."""


class NotFound(Exception):
    """The address answered 404: e.g. no careers page under that name."""


# ----- Asking a source, with answers kept for a while -----

cache: dict[str, tuple[float, Any, int]] = {}  # key: (when it was kept, answer, its size)
cache_lock = threading.Lock()


def keep_answer(key: str, data: Any, size: int) -> None:
    """Keep an answer, removing old answers first, then the oldest until everything fits."""
    with cache_lock:
        now = time.monotonic()
        for old in [k for k, kept in cache.items() if now - kept[0] >= CACHE_SECONDS]:
            del cache[old]
        cache.pop(key, None)
        cache[key] = (now, data, size)
        while len(cache) > MAX_CACHED or sum(kept[2] for kept in cache.values()) > MAX_CACHED_BYTES:
            del cache[next(iter(cache))]


def fetch_json(url: str, body: dict | None = None) -> Any:
    """The JSON at a fixed job-source address, from the cache when it's fresh. With a
    body, it's sent as JSON in a POST (Workday searches this way)."""
    key = url if body is None else f"{url} {json.dumps(body, sort_keys=True)}"
    with cache_lock:
        if (kept := cache.get(key)) and time.monotonic() - kept[0] < CACHE_SECONDS:
            return kept[1]
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url, data=None if body is None else json.dumps(body).encode(), headers=headers
    )
    try:
        # As every page FirmFinds reads: plain urllib followed a redirect anywhere, plain
        # http and this network included (audit, 2026-11-20).
        with open_public_page(request, TIMEOUT_SECONDS) as response:
            answer = response.read(MAX_RESPONSE_BYTES)
        data = json.loads(answer)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise NotFound(url) from error
        if error.code == 429:
            raise JobSearchUnavailable(
                "The free job listings are busy right now. Please try again in a few minutes."
            ) from error
        raise JobSearchUnavailable(UNREACHABLE) from error
    except (OSError, ValueError) as error:
        raise JobSearchUnavailable(UNREACHABLE) from error
    keep_answer(key, data, len(answer))
    return data


# ----- A company's own careers page -----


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
    "$54-$60" an hour was shown as a yearly salary (sweep, 2026-11-06)."""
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


def ashby_salary(compensation: dict) -> dict:
    """The first salary whose period a card can state."""
    for tier in compensation.get("compensationTiers") or []:
        for part in tier.get("components") or []:
            if part.get("compensationType") == "Salary" and pay_period(part.get("interval")):
                return part
    return {}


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
