"""Where job offers come from, none needing a signup or a key (checked 2026-10-26):

- Himalayas (https://himalayas.app/docs/remote-jobs-api): remote jobs at any company. Its
  terms let us show the jobs on our own site, personal or commercial, if Apply uses its
  applicationLink and the page credits Himalayas. Callers without a key share one public
  allowance, so answers are kept for 30 minutes and asked for again only after that.
- A company's own careers page on Greenhouse, Lever, Ashby, or SmartRecruiters: public,
  read-only JSON that each company publishes for its own job listings, straight from
  the employer. Workday careers sites answer the same JSON their own pages ask for; they
  can't be guessed from a name, so careers_site.py finds them linked from the company's
  own website.

Only these fixed https addresses are opened. A careers page's address is built from a
"slug" (e.g. "ramp") made of lowercase letters, digits, and hyphens only, so nothing the
user typed can change which host is visited.
"""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from firmfinds.core.urls import host_of
from firmfinds.discovery.websites import ROBOT_USER_AGENT as USER_AGENT
from firmfinds.jobs.finder import (
    SENIORITY_LEVELS,
    Found,
    Job,
    JobCriteria,
    Level,
    PayPeriod,
    matches_field,
)

HIMALAYAS_SEARCH = "https://himalayas.app/jobs/api/search"
HIMALAYAS_PAGES = 2  # 20 jobs a page
WORKDAY_PAGES = 3  # 20 jobs a page, the most Workday gives at once
SMARTRECRUITERS_JOBS = 100  # the most SmartRecruiters gives at once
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
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
COMPANY_SUFFIXES = re.compile(
    r"\b(inc|llc|ltd|limited|corp|corporation|co|company|gmbh|plc|technologies|labs)\b\.?"
)
UNREACHABLE = "Couldn't reach the job listings right now. Please try again in a minute."

FindJobs = Callable[[JobCriteria], Found]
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
        # Safe to open: only the fixed https job-source addresses in this file.
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # nosec B310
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


def find_jobs(criteria: JobCriteria, fetch: FetchJson = fetch_json) -> Found:
    if criteria.company:
        return careers_page_jobs(criteria, fetch)
    return himalayas_jobs(criteria, fetch)


# ----- Himalayas: remote jobs at any company -----


def himalayas_url(criteria: JobCriteria, page: int) -> str:
    query: dict[str, str | int] = {"q": criteria.field, "country": criteria.country.upper()}
    seniority = {"entry": "Entry-level", "senior": "Senior"}.get(criteria.level or "")
    if seniority:
        query["seniority"] = seniority
    if page > 1:
        query["page"] = page
    return f"{HIMALAYAS_SEARCH}?{urllib.parse.urlencode(query)}"


def himalayas_jobs(criteria: JobCriteria, fetch: FetchJson) -> Found:
    urls = [himalayas_url(criteria, page) for page in range(1, HIMALAYAS_PAGES + 1)]
    with ThreadPoolExecutor(len(urls)) as pool:
        pages = list(pool.map(fetch, urls))
    jobs, seen = [], set()
    for page in pages:
        for result in page.get("jobs", []) if isinstance(page, dict) else []:
            if (job := job_from_himalayas(result)) and job.apply_url not in seen:
                seen.add(job.apply_url)
                jobs.append(job)
    # Himalayas also searches descriptions, so "data analyst" put behavior analysts first
    # (debug round, 2026-11-01). Jobs named for the field come first, in Himalayas'
    # order; the rest stay below, since some are real matches with other titles.
    jobs.sort(key=lambda job: not matches_field(job, criteria.field))
    return Found(jobs, "Himalayas", "https://himalayas.app")


def job_from_himalayas(result: dict) -> Job | None:
    title = text(result.get("title"))
    apply_url = str(result.get("applicationLink") or "")
    if not title or not apply_url.startswith("https://"):
        return None
    countries = [str(place) for place in result.get("locationRestrictions") or []]
    where = (
        ", ".join(countries)
        if 0 < len(countries) <= 3
        else ("many countries" if countries else "anywhere")
    )
    period = pay_period(result.get("salaryPeriod") or "year")
    seniority: Level | None = next(
        (SENIORITY_LEVELS[s] for s in result.get("seniority") or [] if s in SENIORITY_LEVELS),
        None,
    )
    return Job(
        title=title,
        company=text(result.get("companyName")),
        location=f"Remote ({where})",
        salary_min=number(result.get("minSalary")) if period else None,
        salary_max=number(result.get("maxSalary")) if period else None,
        currency=text(result.get("currency")) if period else "",
        pay_period=period or "year",
        seniority=seniority,
        posted=from_unix(result.get("pubDate")),
        contract=text(result.get("employmentType")),
        category=text((result.get("parentCategories") or [""])[0]),
        description=text(result.get("excerpt")),
        apply_url=apply_url,
    )


# ----- A company's own careers page -----


def board_slugs(company: str, website: str = "") -> list[str]:
    """Names a careers page may be under: "Palantir Technologies" with palantir.com gives
    palantir, palantirtechnologies, palantir-technologies."""
    candidates = []
    if site := site_name(website):
        candidates.append(site.split(".")[0])
    plain = COMPANY_SUFFIXES.sub(" ", company.lower())
    words = re.findall(r"[a-z0-9]+", plain) or re.findall(r"[a-z0-9]+", company.lower())
    if words:
        candidates += [words[0], "".join(words), "-".join(words)]
    slugs: list[str] = []
    for slug in candidates:
        if SLUG.fullmatch(slug) and slug not in slugs:
            slugs.append(slug)
    return slugs[:4]


def careers_pages(slug: str) -> list[tuple[str, str, str, Callable[[Any], list[Job]]]]:
    """(name, address to ask, page for people, reader) for each careers-page service."""
    return [
        (
            "Greenhouse",
            f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?pay_transparency=true",
            f"https://job-boards.greenhouse.io/{slug}",
            jobs_from_greenhouse,
        ),
        (
            "Lever",
            f"https://api.lever.co/v0/postings/{slug}?mode=json",
            f"https://jobs.lever.co/{slug}",
            jobs_from_lever,
        ),
        (
            "Ashby",
            f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
            f"https://jobs.ashbyhq.com/{slug}",
            jobs_from_ashby,
        ),
        (
            "SmartRecruiters",
            f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit={SMARTRECRUITERS_JOBS}",
            f"https://jobs.smartrecruiters.com/{slug}",
            jobs_from_smartrecruiters,
        ),
    ]


def careers_page_jobs(criteria: JobCriteria, fetch: FetchJson) -> Found:
    """The company's jobs from its careers page, trying every likely name on every service
    at once. Two companies can share a name ("ramp" on Greenhouse is a 1-job firm in
    Dublin; Ramp the fintech is on Ashby), so a page whose links are on the company's own
    website wins, then the page with the most jobs. If none answers at all, that's said;
    if none exists, the result says no careers page was found."""
    tries = [
        page
        for slug in board_slugs(criteria.company, criteria.website)
        for page in careers_pages(slug)
    ]

    def ask(page) -> list[Job] | Exception:
        try:
            return page[3](fetch(page[1]))
        except (NotFound, JobSearchUnavailable) as error:
            return error

    with ThreadPoolExecutor(min(len(tries), 6) or 1) as pool:
        answers = list(pool.map(ask, tries))
    found = [
        (service, board_url, answer)
        for (service, _, board_url, _), answer in zip(tries, answers, strict=True)
        if isinstance(answer, list) and answer
    ]
    if found:
        site = site_name(criteria.website)
        service, board_url, jobs = max(
            found,
            key=lambda page: (bool(site) and on_site(page[2], site), len(page[2])),
        )
        for_company = [job_for(job, criteria.company) for job in jobs]
        return Found(for_company, f"{criteria.company}'s careers page on {service}", board_url)
    if tries and all(isinstance(answer, JobSearchUnavailable) for answer in answers):
        raise JobSearchUnavailable(UNREACHABLE)
    return Found([], "", "", found_company=False)


def site_name(website: str) -> str:
    """ "https://www.airbnb.com/about" -> "airbnb.com"; "" without a website."""
    if not website:
        return ""
    host = host_of(website if "://" in website else f"https://{website}")
    return host.removeprefix("www.")


def on_site(jobs: list[Job], site: str) -> bool:
    """Whether the jobs link to the company's own website (careers.airbnb.com)."""
    return any(
        host == site or host.endswith(f".{site}") for host in (host_of(j.apply_url) for j in jobs)
    )


def job_for(job: Job, company: str) -> Job:
    """Lever and Ashby don't name the company in each job; the user's name is used."""
    if job.company:
        return job
    return Job(**{**job.__dict__, "company": company})


def jobs_from_greenhouse(data: Any) -> list[Job]:
    jobs = []
    for result in data.get("jobs", []) if isinstance(data, dict) else []:
        title, url = text(result.get("title")), str(result.get("absolute_url") or "")
        if not title or not url.startswith("https://"):
            continue
        pay = next(iter(result.get("pay_input_ranges") or []), {})
        period = greenhouse_pay_period(pay)
        jobs.append(
            Job(
                title=title,
                company=text(result.get("company_name")),
                location=text((result.get("location") or {}).get("name")),
                salary_min=cents(pay.get("min_cents")) if period else None,
                salary_max=cents(pay.get("max_cents")) if period else None,
                currency=text(pay.get("currency_type")) if period else "",
                pay_period=period or "year",
                seniority=None,
                posted=text(result.get("first_published") or result.get("updated_at")),
                contract="",
                category="",
                description="",
                apply_url=url,
            )
        )
    return jobs


def pay_period(words: Any) -> PayPeriod | None:
    """The period words name, "1 HOUR" and "per-hour-wage" included; None when they name
    none, or a multiple of one ("bi-week-salary", "2 WEEK") that a card can't say simply."""
    said = str(words).lower()
    if re.search(r"\bbi\b|\b[2-9]\d* ", said):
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


def jobs_from_lever(data: Any) -> list[Job]:
    jobs = []
    for result in data if isinstance(data, list) else []:
        title, url = text(result.get("text")), str(result.get("hostedUrl") or "")
        if not title or not url.startswith("https://"):
            continue
        categories = result.get("categories") or {}
        pay = result.get("salaryRange") or {}
        period = pay_period(pay.get("interval", ""))
        jobs.append(
            Job(
                title=title,
                company="",
                location=text(categories.get("location")),
                salary_min=number(pay.get("min")) if period else None,
                salary_max=number(pay.get("max")) if period else None,
                currency=text(pay.get("currency")) if period else "",
                pay_period=period or "year",
                seniority=None,
                posted=from_unix(number(result.get("createdAt")), milliseconds=True),
                contract=text(categories.get("commitment")),
                category=text(categories.get("team")),
                description=text(result.get("descriptionPlain"))[:400],
                apply_url=url,
            )
        )
    return jobs


def jobs_from_ashby(data: Any) -> list[Job]:
    jobs = []
    for result in data.get("jobs", []) if isinstance(data, dict) else []:
        title, url = text(result.get("title")), str(result.get("jobUrl") or "")
        if not title or not url.startswith("https://") or result.get("isListed") is False:
            continue
        pay = ashby_salary(result.get("compensation") or {})
        location = text(result.get("location"))
        if result.get("isRemote") and "remote" not in location.lower():
            location = f"{location} · Remote" if location else "Remote"
        jobs.append(
            Job(
                title=title,
                company="",
                location=location,
                salary_min=number(pay.get("minValue")),
                salary_max=number(pay.get("maxValue")),
                currency=text(pay.get("currencyCode")),
                pay_period=pay_period(pay.get("interval", "")) or "year",
                seniority=None,
                posted=text(result.get("publishedAt")),
                contract=re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text(result.get("employmentType"))),
                category=text(result.get("department")),
                description=text(result.get("descriptionPlain"))[:400],
                apply_url=url,
            )
        )
    return jobs


def jobs_from_smartrecruiters(data: Any) -> list[Job]:
    jobs = []
    for result in data.get("content", []) if isinstance(data, dict) else []:
        title, posting = text(result.get("name")), str(result.get("id") or "")
        company = result.get("company") or {}
        identifier = str(company.get("identifier") or "")
        if not title or not SLUG.fullmatch(posting) or not SLUG.fullmatch(identifier.lower()):
            continue
        place = result.get("location") or {}
        location = text(place.get("fullLocation"))
        if place.get("remote") and "remote" not in location.lower():
            location = f"{location} · Remote" if location else "Remote"
        level = text((result.get("experienceLevel") or {}).get("label"))
        jobs.append(
            Job(
                title=title,
                company=text(company.get("name")),
                location=location,
                salary_min=None,
                salary_max=None,
                currency="",
                seniority=SMARTRECRUITERS_LEVELS.get(level),
                posted=text(result.get("releasedDate")),
                contract=text((result.get("typeOfEmployment") or {}).get("label")),
                category=text((result.get("department") or {}).get("label")),
                description="",
                apply_url=f"https://jobs.smartrecruiters.com/{identifier}/{posting}",
            )
        )
    return jobs


SMARTRECRUITERS_LEVELS: dict[str, Level] = {
    "Internship": "entry",
    "Entry Level": "entry",
    "Associate": "junior",
    "Director": "senior",
    "Executive": "senior",
}


def workday_jobs(tenant: str, server: str, site: str, field: str, fetch: FetchJson) -> list[Job]:
    """Jobs from a Workday careers site (e.g. target.wd5.myworkdayjobs.com/targetcareers),
    searched for the field, the first WORKDAY_PAGES pages at once. The address is built
    only from letters, digits, hyphens, and underscores matched on the company's page."""
    base = f"https://{tenant}.{server}.myworkdayjobs.com"
    url = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    bodies = [
        {"appliedFacets": {}, "limit": 20, "offset": 20 * page, "searchText": field}
        for page in range(WORKDAY_PAGES)
    ]
    with ThreadPoolExecutor(len(bodies)) as pool:
        pages = list(pool.map(lambda body: fetch(url, body), bodies))
    jobs, seen = [], set()
    for page in pages:
        for result in page.get("jobPostings", []) if isinstance(page, dict) else []:
            title, path = text(result.get("title")), str(result.get("externalPath") or "")
            if not title or not path.startswith("/job/") or path in seen:
                continue
            seen.add(path)
            jobs.append(
                Job(
                    title=title,
                    company="",
                    location=text(result.get("locationsText")),
                    salary_min=None,
                    salary_max=None,
                    currency="",
                    seniority=None,
                    posted=workday_posted(text(result.get("postedOn"))),
                    contract="",
                    category="",
                    description="",
                    apply_url=f"{base}/{site}{path}",
                )
            )
    return jobs


def workday_posted(posted: str, today: datetime | None = None) -> str:
    """ "Posted Today", "Posted Yesterday", "Posted 3 Days Ago" -> an ISO date; "Posted
    30+ Days Ago" is too vague to date, so it stays unstated."""
    today = today or datetime.now(UTC)
    if "today" in posted.lower():
        days = 0
    elif "yesterday" in posted.lower():
        days = 1
    elif match := re.fullmatch(r"Posted (\d+) Days? Ago", posted, re.IGNORECASE):
        days = int(match.group(1))
    else:
        return ""
    return (today - timedelta(days=days)).isoformat()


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


def from_unix(value: Any, milliseconds: bool = False) -> str:
    seconds = number(value)
    if seconds is None:
        return ""
    if milliseconds:
        seconds /= 1000
    try:
        return datetime.fromtimestamp(seconds, UTC).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""
