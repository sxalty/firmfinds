"""A prep pack's "Open roles at this company": a few of the company's other openings, read
by Find jobs' careers-page reader (jobs/sources.py, jobs/careers_site.py). No search, no
AI, no Tavily credits, and no use of its own: it is part of the pack. When none can be
read, the pack leaves the section out (2026-11-17)."""

import re

from firmfinds.core.models import WebsiteLookup
from firmfinds.discovery.websites import SiteReader
from firmfinds.jobs.careers_site import jobs_on_company_site
from firmfinds.jobs.finder import Job, clean_job_criteria
from firmfinds.jobs.sources import FetchJson, JobSearchUnavailable, careers_page_jobs, fetch_json
from firmfinds.prep.pack import OpenRole, OpenRoles
from firmfinds.prep.posting import Posting, pay_text
from firmfinds.research.evidence import meaningful
from firmfinds.research.graph import InvalidInput

MAX_ROLES = 5
# Of the company's own pages read to find its careers board, when no board is under its
# name (Find jobs reads up to 6; a pack is already a long wait).
MAX_SITE_PAGES = 3


def no_lookup(name: str) -> WebsiteLookup:
    """The pack already knows the company's website, so nothing is looked up."""
    return WebsiteLookup(matches=[])


def job_pay(job: Job) -> str:
    if job.salary_min is None and job.salary_max is None:
        return ""
    low = job.salary_min if job.salary_min is not None else job.salary_max
    return pay_text(
        Posting(
            pay_min=low, pay_max=job.salary_max, currency=job.currency, pay_period=job.pay_period
        )
    )


def same_title(first: str, second: str) -> bool:
    def letters(title: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()

    return bool(letters(first)) and letters(first) == letters(second)


def closeness(job: Job, posting: Posting) -> int:
    """2: the posting's own team; 1: a title sharing a word with the role; 0: neither."""
    team = posting.team.casefold()
    if (
        team
        and job.category
        and (team in job.category.casefold() or job.category.casefold() in team)
    ):
        return 2
    return 1 if meaningful(job.title) & meaningful(posting.role) else 0


def open_roles(
    company: str,
    website: str,
    posting: Posting,
    fetch: FetchJson = fetch_json,
    reader: SiteReader | None = None,
) -> OpenRoles:
    """Up to MAX_ROLES of the company's other openings, the role's own team first, then
    similar titles, then the board's order. Anything that goes wrong gives no roles: the
    pack is about the job already picked."""
    try:
        criteria = clean_job_criteria(company=company, website=website)
        found = careers_page_jobs(criteria, fetch)
        if not found.found_company:
            reader = reader or SiteReader(max_pages=MAX_SITE_PAGES)
            found = jobs_on_company_site(criteria, no_lookup, fetch, reader)
    except (InvalidInput, JobSearchUnavailable):
        return OpenRoles()
    others = [
        job
        for job in found.jobs
        if job.apply_url != posting.link and not same_title(job.title, posting.role)
    ]
    others.sort(key=lambda job: closeness(job, posting), reverse=True)  # stable: board order
    roles = tuple(
        OpenRole(job.title, job.location, job_pay(job), job.apply_url) for job in others[:MAX_ROLES]
    )
    return OpenRoles(roles, found.source, found.source_url)
