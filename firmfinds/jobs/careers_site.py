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

The website can be anyone's, named by a visitor, so its pages (up to 1 MB each) may be
built to wear the server out (security cycle, 2026-11-15). Two things keep a search small
whatever a page holds: every pattern here reads a page in time that grows with its length,
never with its square, and at most MAX_BOARDS careers boards are asked per search.
"""

import re
from collections.abc import Callable, Iterator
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
# A company's pages link to one careers board, sometimes two or three. Each board asked is
# a request this server sends (three for Workday), and a page listing thousands of boards
# made it send them all: 390,000 requests from one search in a test (security cycle,
# 2026-11-15).
MAX_BOARDS = 6
CHECK_UNAVAILABLE = "Couldn't check that company right now. Please try again in a minute."

# Each repeat below has a limit and gives nothing back ("+" after it), and none can run
# across a "<", so a page of "<a <a <a …" is read once, not once from every "<a". The
# earlier single pattern took 6 seconds on 40,000 such characters and about an hour on a
# full page, during which the server answered nobody (tests/security/test_redos.py).
A_TAG = re.compile(r"<a\b([^<>]{0,2000}+)>", re.IGNORECASE)
HREF = re.compile(r"""href=["']([^"'#]{1,2000}+)["']""", re.IGNORECASE)
END_OF_LINK = re.compile(r"</a>", re.IGNORECASE)
TAG = re.compile(r"<[^<>]{0,2000}+>")
MAX_LABEL_CHARS = 1000  # of a link's inside that are read for its words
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
# The name before ".wd5" is read only from where it starts, and is at most 63 characters,
# as a website's name can be: read from every letter of a long run, a page of letters took
# about an hour.
WORKDAY_LINK = re.compile(
    r"(?<![a-z0-9-])([a-z0-9-]{1,63}+)\.(wd[0-9]{1,3})\.myworkdayjobs\.com/"
    r"(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]{1,100}+)"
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
    for tag in A_TAG.finditer(page):
        if not (href := HREF.search(tag.group(1))):
            continue
        url = urljoin(page_url, unescape(href.group(1)).strip())
        own = is_official(url, domain) or brand in host_of(url).split(".")
        if not url.startswith("https://") or not own:
            continue
        if CAREERS_WORDS.search(url.split("?")[0]):
            by_address.append(url)
        elif says_careers(link_words(page, tag.end())):
            by_words.append(url)
    return list(dict.fromkeys(by_address + by_words))


def says_careers(words: str) -> bool:
    return len(words) <= MAX_LINK_WORDS and bool(CAREERS_WORDS.search(words))


def link_words(page: str, start: int) -> str:
    """The words inside the link whose opening tag ends at `start`: up to its "</a>" or
    MAX_LABEL_CHARS characters, without the tags inside it."""
    inside = END_OF_LINK.split(page[start : start + MAX_LABEL_CHARS], maxsplit=1)[0]
    return " ".join(TAG.sub(" ", inside).split())


def likely_careers_pages(site: str) -> list[str]:
    domain = domain_of(site)
    return [
        f"{site}/careers",
        f"{site}/jobs",
        f"https://careers.{domain}",
        f"https://jobs.{domain}",
    ]


def boards_linked(page: str) -> list[tuple[str, str]]:
    """(service, slug) for the first MAX_BOARDS careers boards the page links to."""
    found: list[tuple[str, str]] = []
    for service, pattern in BOARD_LINKS.items():
        for match in pattern.finditer(page):
            board = (service, match.group(1).lower())
            if SLUG.fullmatch(board[1]) and board not in found:
                found.append(board)
                if len(found) == MAX_BOARDS:
                    return found
    return found


def workdays_linked(page: str) -> list[tuple[str, str, str]]:
    """(tenant, server, site) for the first MAX_BOARDS Workday careers sites the page
    links to."""
    found: list[tuple[str, str, str]] = []
    for match in WORKDAY_LINK.finditer(page):
        tenant, server, site = match.groups()
        if site.lower() not in NOT_A_WORKDAY_SITE and (tenant, server, site) not in found:
            found.append((tenant, server, site))
            if len(found) == MAX_BOARDS:
                break
    return found


def boards_to_ask(page: str, asked: set[tuple[str, ...]]) -> Iterator[tuple[str, ...]]:
    """Each careers board the page links to that this search hasn't asked yet, Workday
    sites first, until MAX_BOARDS have been asked in all. `asked` is added to."""
    linked = [("Workday", *site) for site in workdays_linked(page)] + boards_linked(page)
    for board in linked:
        if len(asked) >= MAX_BOARDS:
            return
        if board not in asked:
            asked.add(board)
            yield board


def jobs_on_board(board: tuple[str, ...], criteria: JobCriteria, fetch: FetchJson) -> Found | None:
    """The board's jobs, or None when it has none or can't be asked."""
    service, *names = board
    try:
        if service == "Workday":
            tenant, server, site = names
            jobs = workday_jobs(tenant, server, site, criteria.field, fetch)
            url = f"https://{tenant}.{server}.myworkdayjobs.com/{site}"
            return found_on(jobs, criteria, service, url) if jobs else None
        for name, api_url, board_url, reader in careers_pages(names[0]):
            if name == service and (jobs := reader(fetch(api_url))):
                return found_on(jobs, criteria, service, board_url)
    except (NotFound, JobSearchUnavailable):
        return None
    return None


def jobs_linked(
    page: str, criteria: JobCriteria, fetch: FetchJson, asked: set[tuple[str, ...]] | None = None
) -> Found | None:
    """The jobs on the first careers service the page links to that has any. `asked` holds
    the boards already asked in this search, whichever page linked them: each is asked
    once, and no more than MAX_BOARDS in all."""
    asked = set() if asked is None else asked
    for board in boards_to_ask(page, asked):
        if found := jobs_on_board(board, criteria, fetch):
            return found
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
    asked: set[tuple[str, ...]] = set()
    while to_read and reader.pages_left > 0:
        url = to_read.pop(0)
        if not (page := reader.read(url)):
            continue
        final_url, text = page
        if found := jobs_linked(text, criteria, fetch, asked):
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
