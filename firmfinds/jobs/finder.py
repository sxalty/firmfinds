"""A job search's criteria and the jobs a company's careers page lists (jobs/sources.py,
jobs/careers_site.py), which prep sheets read a posting and the company's other open roles
from. Until 2026-11-17 this also filtered and showed the old site's Find jobs results
(archive/old-tools branch).
"""

from dataclasses import dataclass
from typing import Literal

from firmfinds.research.graph import InvalidInput

MAX_FIELD_CHARS = 80
Level = Literal["entry", "junior", "mid", "senior"]
PayPeriod = Literal["year", "month", "week", "day", "hour"]


@dataclass(frozen=True)
class JobCriteria:
    company: str
    website: str  # the company's website when known, to find its careers page
    field: str = ""  # a word to ask a Workday site for; "" lists every job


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


def clean_job_criteria(company: str, website: str = "", field: str = "") -> JobCriteria:
    company = " ".join(company.split())
    field = " ".join(field.split())
    website = website.strip()
    if not company:
        raise InvalidInput("Enter a company.")
    for label, value in (("field", field), ("company", company)):
        if len(value) > MAX_FIELD_CHARS:
            raise InvalidInput(f"Keep the {label} under {MAX_FIELD_CHARS} characters.")
    if len(website) > 200:
        raise InvalidInput("That website is too long.")
    return JobCriteria(company, website, field)
