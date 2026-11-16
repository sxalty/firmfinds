"""Finding a company's jobs through its own website, with its pages and job sources faked."""

import urllib.error
from datetime import UTC, datetime

import pytest

from firmfinds.core.models import WebsiteLookup, WebsiteMatch
from firmfinds.jobs.careers_site import (
    MAX_BOARDS,
    SiteReader,
    careers_links,
    jobs_on_company_site,
)
from firmfinds.jobs.finder import clean_job_criteria
from firmfinds.jobs.sources import (
    JobSearchUnavailable,
    NotFound,
    jobs_from_smartrecruiters,
    workday_posted,
)

WORKDAY_PAGE = {
    "total": 2,
    "jobPostings": [
        {
            "title": "Data Analyst",
            "externalPath": "/job/Minneapolis/Data-Analyst_R1",
            "locationsText": "Minneapolis, MN",
            "postedOn": "Posted Yesterday",
        },
        {"title": "No address", "externalPath": "", "postedOn": "Posted Today"},
    ],
}


def fake_site(pages: dict[str, str], robots: dict[str, str] | None = None):
    """Pages by exact address; robots.txt by site, none (404) when not given. Records
    every address asked for."""
    asked: list[str] = []

    def get(url: str) -> tuple[str, str]:
        asked.append(url)
        if url.endswith("/robots.txt"):
            site = url.removesuffix("/robots.txt")
            if robots and site in robots:
                return url, robots[site]
        elif url in pages:
            return url, pages[url]
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)  # type: ignore[arg-type]

    get.asked = asked  # type: ignore[attr-defined]
    return get


def fake_fetch(answers: dict[str, object]):
    """Job-source answers by address; records (address, body)."""
    asked: list[tuple[str, dict | None]] = []

    def fetch(url: str, body: dict | None = None):
        asked.append((url, body))
        if url in answers:
            return answers[url]
        return {}

    fetch.asked = asked  # type: ignore[attr-defined]
    return fetch


def exists(website: str):
    return lambda name: WebsiteLookup(
        matches=[WebsiteMatch(company=name, website=website, checked=True)]
    )


def test_a_company_that_does_not_exist_is_said_so_without_reading_any_page():
    get = fake_site({})
    found = jobs_on_company_site(
        clean_job_criteria(company="Xqzzyco"),
        look_up=lambda name: WebsiteLookup(matches=[]),
        reader=SiteReader(get),
    )

    assert found.exists is False and found.jobs == []
    assert get.asked == []  # type: ignore[attr-defined]


def test_a_misspelled_company_offers_the_name_it_may_mean():
    found = jobs_on_company_site(
        clean_job_criteria(company="Datadg"),
        look_up=lambda name: WebsiteLookup(
            matches=[],
            did_you_mean=[WebsiteMatch(company="Datadog", website="datadoghq.com", checked=True)],
        ),
        reader=SiteReader(fake_site({})),
    )

    assert found.exists is False and found.did_you_mean == ("Datadog",)


def test_when_the_company_could_not_be_checked_it_is_not_called_missing():
    with pytest.raises(JobSearchUnavailable, match="Couldn't check"):
        jobs_on_company_site(
            clean_job_criteria(company="Acme"),
            look_up=lambda name: WebsiteLookup(matches=[], unsure=True),
            reader=SiteReader(fake_site({})),
        )


def test_jobs_come_from_the_workday_site_its_careers_page_links_to():
    pages = {
        "https://www.acme.example": '<a href="/about">About</a>',
        "https://www.acme.example/careers": (
            '<a href="https://acme.wd5.myworkdayjobs.com/en-US/AcmeCareers/login">Search jobs</a>'
        ),
    }
    api = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs"
    fetch = fake_fetch({api: WORKDAY_PAGE})

    found = jobs_on_company_site(
        clean_job_criteria(field="Data analyst", company="Acme"),
        look_up=exists("www.acme.example"),
        fetch=fetch,
        reader=SiteReader(fake_site(pages)),
    )

    assert [job.title for job in found.jobs] == ["Data Analyst"]
    job = found.jobs[0]
    assert job.company == "Acme"
    assert job.apply_url == (
        "https://acme.wd5.myworkdayjobs.com/AcmeCareers/job/Minneapolis/Data-Analyst_R1"
    )
    assert found.source == "Acme's careers page on Workday"
    assert fetch.asked[0] == (  # type: ignore[attr-defined]
        api,
        {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "Data analyst"},
    )


def test_a_board_linked_under_another_name_is_found():
    pages = {
        "https://acme.example": '<a href="https://jobs.lever.co/acme-corp-123">Open roles</a>',
    }
    posting = {
        "text": "Designer",
        "hostedUrl": "https://jobs.lever.co/acme-corp-123/1",
        "categories": {},
    }
    fetch = fake_fetch({"https://api.lever.co/v0/postings/acme-corp-123?mode=json": [posting]})

    found = jobs_on_company_site(
        clean_job_criteria(company="Acme", website="acme.example"),
        look_up=lambda name: pytest.fail("a known website needs no check"),
        fetch=fetch,
        reader=SiteReader(fake_site(pages)),
    )

    assert [job.title for job in found.jobs] == ["Designer"]
    assert found.source_url == "https://jobs.lever.co/acme-corp-123"


def test_a_site_that_asks_robots_to_stay_away_is_linked_not_read():
    pages = {
        "https://bigco.example": '<a href="/about/careers/">Careers</a>',
        "https://bigco.example/about/careers/": "the job list",
    }
    get = fake_site(pages, robots={"https://bigco.example": "User-agent: *\nDisallow: /about/"})

    found = jobs_on_company_site(
        clean_job_criteria(company="BigCo", website="bigco.example"),
        look_up=exists("bigco.example"),
        fetch=fake_fetch({}),
        reader=SiteReader(get),
    )

    assert found.exists is True and found.found_company is False and found.jobs == []
    assert found.careers_url == "https://bigco.example/about/careers/"
    assert "https://bigco.example/about/careers/" not in get.asked  # type: ignore[attr-defined]


def test_a_site_whose_robots_rules_cannot_be_read_is_not_read():
    def refuses(url: str):
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)  # type: ignore[arg-type]

    reader = SiteReader(refuses)

    assert reader.read("https://acme.example/careers") is None
    assert reader.pages_left == 6  # nothing was read


def test_a_site_whose_robots_rules_cannot_be_reached_is_not_read():
    def unreachable(url: str):
        raise OSError("connection reset")

    reader = SiteReader(unreachable)

    assert reader.read("https://acme.example/careers") is None
    assert reader.pages_left == 6


def test_when_the_linked_workday_site_is_down_the_next_linked_board_is_used():
    pages = {
        "https://acme.example": (
            '<a href="https://acme.wd1.myworkdayjobs.com/Careers">Jobs</a>'
            '<a href="https://jobs.ashbyhq.com/acme">More jobs</a>'
        ),
    }
    workday = "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/Careers/jobs"
    ashby = "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true"
    posting = {"title": "Engineer", "jobUrl": "https://jobs.ashbyhq.com/acme/1"}

    def fetch(url: str, body: dict | None = None):
        if url == workday:
            raise JobSearchUnavailable("down")
        return {"jobs": [posting]} if url == ashby else {}

    found = jobs_on_company_site(
        clean_job_criteria(company="Acme", website="acme.example"),
        look_up=exists("acme.example"),
        fetch=fetch,
        reader=SiteReader(fake_site(pages)),
    )

    assert [job.title for job in found.jobs] == ["Engineer"]
    assert found.source == "Acme's careers page on Ashby"


def test_a_page_listing_thousands_of_careers_boards_has_only_a_few_asked():
    """Each board asked is a request the server sends (three for Workday). A page listing
    thousands made one job search send 390,000 (security cycle, 2026-11-15)."""
    boards = "".join(
        f'<a href="https://t{n}.wd5.myworkdayjobs.com/site{n}">w</a>'
        f'<a href="https://jobs.lever.co/board{n}">l</a>'
        for n in range(2_000)
    )
    links = "".join(f'<a href="/careers/{n}">Careers {n}</a>' for n in range(20))
    asked: list[str] = []

    def fetch(url: str, body: dict | None = None):
        asked.append(url)
        raise NotFound(url)

    def get(url: str) -> tuple[str, str]:
        return url, "" if url.endswith("/robots.txt") else boards + links

    found = jobs_on_company_site(
        clean_job_criteria(company="Acme", website="acme.example"),
        look_up=exists("acme.example"),
        fetch=fetch,
        reader=SiteReader(get),
    )

    assert not found.found_company
    assert len(asked) <= MAX_BOARDS * 3  # a Workday site is asked for three pages of jobs


def test_a_board_linked_from_every_page_is_asked_once():
    board = '<a href="https://jobs.lever.co/acme">Open roles</a><a href="/careers">Careers</a>'
    pages = {"https://acme.example": board, "https://acme.example/careers": board}
    fetch = fake_fetch({})

    jobs_on_company_site(
        clean_job_criteria(company="Acme", website="acme.example"),
        look_up=exists("acme.example"),
        fetch=fetch,
        reader=SiteReader(fake_site(pages)),
    )

    assert [url for url, _ in fetch.asked].count(  # type: ignore[attr-defined]
        "https://api.lever.co/v0/postings/acme?mode=json"
    ) == 1


def test_links_are_read_however_they_are_written():
    page = (
        "<A HREF='/join'><span class=\"x\">Join us</span></A>"
        '<a class="nav" href="https://acme.example/about/careers">Life at Acme</a>'
        '<a href="/blog">A long sentence that happens to mention our careers page</a>'
    )

    assert careers_links("https://acme.example", page, "acme.example") == [
        "https://acme.example/about/careers",
        "https://acme.example/join",
    ]


def test_no_more_than_six_pages_are_read():
    links = "".join(f'<a href="/careers/{n}">Careers {n}</a>' for n in range(20))
    pages = {"https://acme.example": links} | {
        f"https://acme.example/careers/{n}": links for n in range(20)
    }
    get = fake_site(pages)

    jobs_on_company_site(
        clean_job_criteria(company="Acme", website="acme.example"),
        look_up=exists("acme.example"),
        fetch=fake_fetch({}),
        reader=SiteReader(get),
    )

    read = [url for url in get.asked if not url.endswith("robots.txt")]  # type: ignore[attr-defined]
    assert len(read) == 6


def test_careers_links_prefer_the_address_and_ignore_sentences_and_other_sites():
    page = """
        <a href="/gtc/sessions/robotics/">Join us at GTC for robotics sessions and more talks</a>
        <a href="/team">Join us</a>
        <a href="/about/careers/">Working here</a>
        <a href="https://www.amazon.jobs">Careers</a>
        <a href="https://jobs.otherfirm.example">Careers</a>
    """

    assert careers_links("https://www.acme.example/", page, "acme.example") == [
        "https://www.acme.example/about/careers/",
        "https://www.acme.example/team",
    ]
    assert careers_links("https://www.amazon.com/", page, "amazon.com") == [
        "https://www.amazon.com/about/careers/",
        "https://www.amazon.jobs",  # its brand's own domain
        "https://www.amazon.com/team",
    ]


def test_workday_dates_are_read_when_they_say_how_long_ago():
    today = datetime(2026, 10, 27, tzinfo=UTC)

    assert workday_posted("Posted Today", today).startswith("2026-10-27")
    assert workday_posted("Posted Yesterday", today).startswith("2026-10-26")
    assert workday_posted("Posted 3 Days Ago", today).startswith("2026-10-24")
    assert workday_posted("Posted 30+ Days Ago", today) == ""


def test_smartrecruiters_jobs_link_to_their_own_page():
    data = {
        "content": [
            {
                "id": "744000157599199",
                "name": "Personal Trainer",
                "company": {"identifier": "Equinox", "name": "Equinox"},
                "releasedDate": "2026-10-24T01:27:06.144Z",
                "location": {"fullLocation": "San Francisco, CA, United States"},
                "typeOfEmployment": {"label": "Full-time"},
                "experienceLevel": {"label": "Entry Level"},
            }
        ]
    }

    [job] = jobs_from_smartrecruiters(data)

    assert job.apply_url == "https://jobs.smartrecruiters.com/Equinox/744000157599199"
    assert (job.company, job.seniority, job.contract) == ("Equinox", "entry", "Full-time")


def test_a_misspelled_name_finds_the_careers_board_under_its_websites_name():
    """2026-11-06: "Databrick" gave no jobs, though the lookup found databricks.com
    and Databricks' board has them."""
    board = {
        "jobs": [
            {
                "title": "Data Science Intern",
                "absolute_url": "https://job-boards.greenhouse.io/databricks/jobs/1",
            }
        ]
    }

    def fetch(url, body=None):
        if "boards/databricks/" in url:
            return board
        raise NotFound(url)

    criteria = clean_job_criteria(company="Databrick")
    lookup = WebsiteLookup(
        matches=[WebsiteMatch(company="Databricks", website="https://databricks.com")]
    )

    found = jobs_on_company_site(criteria, lambda name: lookup, fetch)

    assert [job.title for job in found.jobs] == ["Data Science Intern"]
    assert found.found_company
