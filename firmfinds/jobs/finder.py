"""Job finder: what the user asked for, the level a job states, and each job as the page
shows it.

Listings come from sources that need no signup and no key (2026-10-26): remote jobs
at any company from Himalayas, and one company's jobs from its own careers page on
Greenhouse, Lever, Ashby, SmartRecruiters or Workday (sources.py, careers_site.py).
Adzuna was dropped for its reputation and its signup. A job's level is the one its title
states, else the one the source gives; jobs that state no level, or no salary when a
salary range is chosen, are listed after the matches, not hidden.
"""

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote_plus

from firmfinds.research.graph import InvalidInput

MAX_FIELD_CHARS = 80
MAX_SALARY = 10_000_000
Level = Literal["entry", "junior", "mid", "senior"]
PayPeriod = Literal["year", "month", "week", "day", "hour"]
LEVEL_NAMES = {"entry": "Entry level", "junior": "Junior", "mid": "Mid level", "senior": "Senior"}
CHOOSABLE_LEVELS = ("entry", "junior", "senior")

# Countries a remote job can be open to (Himalayas' filter), with their currency.
COUNTRIES = {
    "us": ("United States", "USD"),
    "gb": ("United Kingdom", "GBP"),
    "ca": ("Canada", "CAD"),
    "au": ("Australia", "AUD"),
    "nz": ("New Zealand", "NZD"),
    "in": ("India", "INR"),
    "sg": ("Singapore", "SGD"),
    "za": ("South Africa", "ZAR"),
    "de": ("Germany", "EUR"),
    "fr": ("France", "EUR"),
    "nl": ("Netherlands", "EUR"),
    "be": ("Belgium", "EUR"),
    "at": ("Austria", "EUR"),
    "es": ("Spain", "EUR"),
    "it": ("Italy", "EUR"),
    "ch": ("Switzerland", "CHF"),
    "pl": ("Poland", "PLN"),
    "br": ("Brazil", "BRL"),
    "mx": ("Mexico", "MXN"),
}

# Words in a title that state its level. "Staff" is senior only next to engineering-type
# roles: a "Staff Nurse" or "Staff Accountant" is an ordinary, often early, position.
LEVEL_WORDS: dict[Level, re.Pattern] = {
    "entry": re.compile(
        r"\b(entry[- ]level|graduate|new grad|intern(ship)?|trainee|apprentice(ship)?|co-?op)\b",
        re.IGNORECASE,
    ),
    "junior": re.compile(r"\b(junior|jr\.?|associate|assistant)\b", re.IGNORECASE),
    "senior": re.compile(
        r"\b(senior|sr\.?|lead|principal|head of|director|chief|vp|vice president"
        r"|staff (engineer|developer|scientist|designer|software))\b",
        re.IGNORECASE,
    ),
}
# A Roman-numeral grade at the end: "Engineer I" is junior; "Engineer III" and up are
# senior. Case matters: "Analyst i" isn't a grade.
JUNIOR_GRADE = re.compile(r"\sI\s*$")
SENIOR_GRADE = re.compile(r"\s(III|IV|V)\s*$")
# Himalayas' seniority labels.
SENIORITY_LEVELS: dict[str, Level] = {
    "Entry-level": "entry",
    "Mid-level": "mid",
    "Senior": "senior",
    "Manager": "senior",
    "Director": "senior",
    "Executive": "senior",
}


@dataclass(frozen=True)
class JobCriteria:
    field: str  # "" lists every job at the company
    company: str  # "" searches remote jobs at all companies
    website: str  # the company's website when known, to find its careers page
    country: str
    salary_min: int | None
    salary_max: int | None
    level: Level | None


@dataclass(frozen=True)
class Job:
    title: str
    company: str
    location: str
    salary_min: float | None
    salary_max: float | None
    currency: str  # e.g. "USD", or "" when no salary is stated
    seniority: Level | None  # what the source says, when it says
    posted: str  # ISO date and time
    contract: str  # e.g. "Full time", or ""
    category: str
    description: str
    apply_url: str
    pay_period: PayPeriod = "year"  # what salary_min and salary_max are per


@dataclass(frozen=True)
class Found:
    """A search's jobs, and where they came from, for the credit line."""

    jobs: list[Job]
    source: str  # "Himalayas", or "Acme's careers page on Greenhouse"
    source_url: str
    found_company: bool = True  # False: no careers page was found for the company
    exists: bool = True  # False: no company by that name was found at all
    careers_url: str = ""  # the company's own careers site, when its jobs can't be read
    did_you_mean: tuple[str, ...] = ()  # names meant by a misspelling ("Datadg" -> Datadog)


def clean_job_criteria(
    field: str = "",
    company: str = "",
    country: str = "us",
    salary_min: str = "",
    salary_max: str = "",
    level: str = "",
    website: str = "",
) -> JobCriteria:
    field = " ".join(field.split())
    company = " ".join(company.split())
    website = website.strip()
    if not field and not company:
        raise InvalidInput("Enter a field or job title, or a company.")
    for label, value in (("field", field), ("company", company)):
        if len(value) > MAX_FIELD_CHARS:
            raise InvalidInput(f"Keep the {label} under {MAX_FIELD_CHARS} characters.")
    if len(website) > 200:
        raise InvalidInput("That website is too long.")
    country = country.strip().lower() or "us"
    if country not in COUNTRIES:
        raise InvalidInput("Pick a country from the list.")
    low, high = salary(salary_min), salary(salary_max)
    if low is not None and high is not None and low > high:
        raise InvalidInput("The lowest salary is above the highest.")
    level = level.strip().lower()
    if level and level not in CHOOSABLE_LEVELS:
        raise InvalidInput("Pick a level from the list.")
    return JobCriteria(field, company, website, country, low, high, level or None)  # type: ignore[arg-type]


def salary(text: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    # isascii: "²" counts as a digit but int() refuses it. The length: int() also refuses
    # thousands of digits (sweep, 2026-11-06: both were server errors).
    if not (text.isascii() and text.isdigit()) or len(text) > 8 or int(text) > MAX_SALARY:
        raise InvalidInput("Pick a salary range from the list.")
    return int(text) or None


def title_level(title: str) -> Level | None:
    """The level a job title states, or None when it doesn't say."""
    if LEVEL_WORDS["senior"].search(title) or SENIOR_GRADE.search(title):
        return "senior"
    if LEVEL_WORDS["entry"].search(title):
        return "entry"
    if LEVEL_WORDS["junior"].search(title) or JUNIOR_GRADE.search(title):
        return "junior"
    return None


def job_level(job: Job) -> Level | None:
    return title_level(job.title) or job.seniority


def salary_fit(job: Job, criteria: JobCriteria) -> bool | None:
    """Whether the job's pay overlaps the chosen range: None when there's no range, or the
    job states no yearly salary in this country's currency (the ranges are yearly)."""
    if criteria.salary_min is None and criteria.salary_max is None:
        return None
    if job.pay_period != "year":
        return None
    if job.currency != COUNTRIES[criteria.country][1] or (
        job.salary_min is None and job.salary_max is None
    ):
        return None
    low = job.salary_min if job.salary_min is not None else job.salary_max
    high = job.salary_max if job.salary_max is not None else job.salary_min
    return (criteria.salary_min is None or high >= criteria.salary_min) and (  # type: ignore[operator]
        criteria.salary_max is None or low <= criteria.salary_max  # type: ignore[operator]
    )


def matches_field(job: Job, field: str) -> bool:
    """Every word of the field is a word of the title or category, maybe with a common
    ending ("data analyst" matches "Senior Analysts, Data Platform"; "engineer" matches
    "Engineering Manager"; "AI" doesn't match "Maintenance"). It filters a company's careers
    page, which has no search of its own, and puts Himalayas' matching jobs first."""
    text = f"{job.title} {job.category}".lower()
    return all(
        re.search(rf"\b{word}(?:s|es|ing|ed|ers?)?\b", text)
        for word in re.findall(r"\w+", field.lower())
    )


def sorted_jobs(jobs: list[Job], criteria: JobCriteria) -> tuple[list[Job], list[Job]]:
    """Jobs that state the chosen level and salary, then jobs that don't state them. Jobs
    at another stated level or outside the salary range are left out."""
    matches, unstated = [], []
    for job in jobs:
        level = job_level(job)
        fits_salary = salary_fit(job, criteria)
        if (criteria.level and level not in (criteria.level, None)) or fits_salary is False:
            continue
        no_range = criteria.salary_min is None and criteria.salary_max is None
        has_salary = no_range or fits_salary is True
        has_level = criteria.level is None or level == criteria.level
        (matches if has_salary and has_level else unstated).append(job)
    return matches, unstated


def describe_job_criteria(criteria: JobCriteria) -> str:
    where = (
        f"at {criteria.company}"
        if criteria.company
        else f"remote, open to {COUNTRIES[criteria.country][0]}"
    )
    parts = [part for part in (criteria.field, where) if part]
    if criteria.level:
        parts.append(LEVEL_NAMES[criteria.level])
    return " · ".join(parts)


def job_view(job: Job) -> dict:
    """What a job card shows. Text from the listing is shown as text, never as HTML."""
    level = job_level(job)
    return {
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "currency": job.currency,
        "pay_period": job.pay_period,
        "level": LEVEL_NAMES[level] if level else None,
        "posted": job.posted,
        "contract": job.contract,
        "category": job.category,
        "description": job.description,
        "apply_url": job.apply_url,
        # A search link, not a guessed profile: a guessed address could be the wrong firm.
        "linkedin_url": (
            f"https://www.linkedin.com/search/results/companies/?keywords={quote_plus(job.company)}"
            if job.company
            else None
        ),
    }


def jobs_result(criteria: JobCriteria, found: Found) -> dict:
    jobs = found.jobs
    if criteria.company and criteria.field:
        jobs = [job for job in jobs if matches_field(job, criteria.field)]
    matches, unstated = sorted_jobs(jobs, criteria)
    return {
        "criteria": describe_job_criteria(criteria),
        "company": criteria.company or None,
        "found_company": found.found_company,
        "exists": found.exists,
        "careers_url": found.careers_url or None,
        "did_you_mean": list(found.did_you_mean),
        "source": found.source,
        "source_url": found.source_url,
        "level": LEVEL_NAMES[criteria.level] if criteria.level else None,
        "jobs": [job_view(job) for job in matches],
        "not_stated": [job_view(job) for job in unstated],
    }
