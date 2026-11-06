"""When no careers board has a company under its name, look on the company's own website
(2026-10-27).

    is there a company by that name? 1 AI call, never a search credit; if not, say so
    → its homepage and likely careers pages (/careers, /jobs, careers.<domain>, …), at
      most MAX_PAGES reads, each one allowed by the site's robots.txt
    → a link there to a careers service with public job listings (Workday, Greenhouse,
      Lever, Ashby, SmartRecruiters): its jobs
    → otherwise a link to the careers page: sites that build their list in the browser,
      or ask robots to stay away (Apple, Google), are opened by the user instead

Pages are read as FirmFinds, never disguised as a browser, and only public https sites
are visited (the same checks as the website check in discovery/websites.py).
"""

import re
from collections.abc import Callable
from dataclasses import replace
from html import unescape
from urllib.parse import urljoin

from firmfinds.core.models import WebsiteLookup
from firmfinds.core.urls import domain_of, host_of, is_official
from firmfinds.discovery.websites import SiteReader, homepage
from firmfinds.jobs.finder import Found, Job, JobCriteria
from firmfinds.jobs.sources import (
    SLUG,
    FetchJson,
    JobSearchUnavailable,
    NotFound,
    board_slugs,
    careers_page_jobs,
    careers_pages,
    fetch_json,
    job_for,
    workday_jobs,
)

MAX_PAGES = 6
CHECK_UNAVAILABLE = "Couldn't check that company right now. Please try again in a minute."

LINK = re.compile(r"<a\b[^>]*?href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
CAREERS_WORDS = re.compile(
    r"careers?|jobs|join (?:us|our team)|work (?:with|for) us|open (?:roles|positions)"
    r"|search (?:all )?(?:jobs|roles)|job openings",
    re.I,
)
# The careers services a page may link to, by the part of the address that names the board.
BOARD_LINKS = {
    "Greenhouse": re.compile(
        r"(?:boards|job-boards)(?:-api)?\.greenhouse\.io/(?:embed/job_board\?for=|v1/boards/)?([a-z0-9-]+)"
    ),
    "Lever": re.compile(r"jobs\.lever\.co/([a-z0-9-]+)"),
    "Ashby": re.compile(r"jobs\.ashbyhq\.com/([a-z0-9-]+)"),
    "SmartRecruiters": re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9-]+)"),
}
WORKDAY_LINK = re.compile(
    r"([a-z0-9-]+)\.(wd[0-9]{1,3})\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"
)
MAX_LINK_WORDS = 30  # characters
NOT_A_WORKDAY_SITE = {"wday", "login", "en", "job"}

LookUp = Callable[[str], WebsiteLookup]
JobsOnSite = Callable[[JobCriteria, LookUp], Found]


def careers_links(page_url: str, page: str, domain: str) -> list[str]:
    """Links on the page that look like its careers pages, on the company's own site
    (careers.equinox.com) or brand (amazon.jobs). Links whose address says so come first;
    a link counts by its words alone only if they're short, like "Careers" or "Join us",
    not a sentence that happens to contain them."""
    brand = domain.split(".")[0]
    by_address: list[str] = []
    by_words: list[str] = []
    for href, label in LINK.findall(page):
        url = urljoin(page_url, unescape(href).strip())
        words = " ".join(re.sub(r"<[^>]+>", " ", label).split())
        own = is_official(url, domain) or brand in host_of(url).split(".")
        if not url.startswith("https://") or not own:
            continue
        if CAREERS_WORDS.search(url.split("?")[0]):
            by_address.append(url)
        elif len(words) <= MAX_LINK_WORDS and CAREERS_WORDS.search(words):
            by_words.append(url)
    return list(dict.fromkeys(by_address + by_words))


def likely_careers_pages(site: str) -> list[str]:
    domain = domain_of(site)
    return [
        f"{site}/careers",
        f"{site}/jobs",
        f"https://careers.{domain}",
        f"https://jobs.{domain}",
    ]


def boards_linked(page: str) -> list[tuple[str, str]]:
    """(service, slug) for each careers board the page links to."""
    found: list[tuple[str, str]] = []
    for service, pattern in BOARD_LINKS.items():
        for slug in pattern.findall(page):
            if SLUG.fullmatch(slug.lower()) and (service, slug.lower()) not in found:
                found.append((service, slug.lower()))
    return found


def workdays_linked(page: str) -> list[tuple[str, str, str]]:
    """(tenant, server, site) for each Workday careers site the page links to."""
    found: list[tuple[str, str, str]] = []
    for tenant, server, site in WORKDAY_LINK.findall(page):
        if site.lower() not in NOT_A_WORKDAY_SITE and (tenant, server, site) not in found:
            found.append((tenant, server, site))
    return found


def jobs_linked(page: str, criteria: JobCriteria, fetch: FetchJson) -> Found | None:
    """The jobs on the first careers service the page links to that has any."""
    for tenant, server, site in workdays_linked(page):
        try:
            if jobs := workday_jobs(tenant, server, site, criteria.field, fetch):
                url = f"https://{tenant}.{server}.myworkdayjobs.com/{site}"
                return found_on(jobs, criteria, "Workday", url)
        except (NotFound, JobSearchUnavailable):
            continue
    for service, slug in boards_linked(page):
        for name, api_url, board_url, reader in careers_pages(slug):
            if name != service:
                continue
            try:
                if jobs := reader(fetch(api_url)):
                    return found_on(jobs, criteria, service, board_url)
            except (NotFound, JobSearchUnavailable):
                continue
    return None


def found_on(jobs: list[Job], criteria: JobCriteria, service: str, url: str) -> Found:
    return Found(
        [job_for(job, criteria.company) for job in jobs],
        f"{criteria.company}'s careers page on {service}",
        url,
    )


def careers_board_of(criteria: JobCriteria, fetch: FetchJson) -> Found | None:
    """The jobs on a careers board under the website's name, or None; not asked again when
    the website's name is one the company's own name already tried."""
    if set(board_slugs(criteria.company, criteria.website)) == set(board_slugs(criteria.company)):
        return None
    try:
        found = careers_page_jobs(criteria, fetch)
    except JobSearchUnavailable:
        return None
    return found if found.found_company else None


def jobs_on_company_site(
    criteria: JobCriteria,
    look_up: LookUp,
    fetch: FetchJson = fetch_json,
    reader: SiteReader | None = None,
) -> Found:
    """The company's jobs found through its own website, else a link to its careers page,
    or, when there is no such company, that it wasn't found."""
    website = criteria.website
    if not website:
        lookup = look_up(criteria.company)
        if lookup.unsure:
            raise JobSearchUnavailable(CHECK_UNAVAILABLE)
        if not lookup.matches:
            meant = tuple(match.company for match in lookup.did_you_mean)
            return Found([], "", "", found_company=False, exists=False, did_you_mean=meant)
        website = lookup.matches[0].website
        # The name as typed had no careers board, but its website's name may ("Databrick"
        # found databricks.com, whose board is under "databricks"; 2026-11-06).
        found = careers_board_of(replace(criteria, website=website), fetch)
        if found:
            return found
    site = homepage(website)
    if not site:
        return Found([], "", "", found_company=False)
    reader = reader or SiteReader(max_pages=MAX_PAGES)
    domain = domain_of(site)
    to_read, seen = [site], {site}
    careers_url = ""
    while to_read and reader.pages_left > 0:
        url = to_read.pop(0)
        if not (page := reader.read(url)):
            continue
        final_url, text = page
        if found := jobs_linked(text, criteria, fetch):
            return found
        links = careers_links(final_url, text, domain)[:2]
        if url == site:
            careers_url = links[0] if links else ""
            links += likely_careers_pages(site)
        else:
            careers_url = careers_url or final_url
        for link in links:
            if link not in seen:
                seen.add(link)
                to_read.append(link)
    return Found([], "", "", found_company=False, careers_url=careers_url or site)
