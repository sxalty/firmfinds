"""A pack's open roles, from the careers-page reader with its job sources faked."""

import json
import urllib.error
from pathlib import Path

from firmfinds.discovery.websites import SiteReader
from firmfinds.jobs.sources import JobSearchUnavailable, NotFound
from firmfinds.prep.posting import Posting
from firmfinds.prep.roles import MAX_ROLES, open_roles

ASHBY = "https://api.ashbyhq.com/posting-api/job-board/ramp?includeCompensation=true"
RAMP = json.loads((Path(__file__).parent / "postings" / "ashby_ramp.json").read_text())
ANDROID = "https://jobs.ashbyhq.com/ramp/f564dcf9-9390-4a3f-896f-8047a5086040"


def board(answers: dict[str, object]):
    def fetch(url: str, body: dict | None = None):
        if url not in answers:
            raise NotFound(url)
        if isinstance(answers[url], Exception):
            raise answers[url]
        return answers[url]

    return fetch


def no_site() -> SiteReader:
    def get(url: str) -> tuple[str, str]:
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)  # type: ignore[arg-type]

    return SiteReader(get, max_pages=3)


def job(title: str, department: str = "Engineering", n: int = 0) -> dict:
    return {
        "id": f"id-{n}",
        "title": title,
        "department": department,
        "location": "New York, NY",
        "isListed": True,
        "jobUrl": f"https://jobs.ashbyhq.com/ramp/id-{n}",
    }


def test_other_roles_are_listed_with_location_pay_and_link_but_not_the_job_itself():
    posting = Posting(company="Ramp", role="Software Engineer, Android", link=ANDROID)
    found = open_roles("Ramp", "https://ramp.com", posting, board({ASHBY: RAMP}), no_site())
    (role,) = found.roles
    assert role.title == "Software Engineer, Security, Cloud"
    assert role.location.startswith("New York, NY")
    assert role.pay == "$211,400–$290,600 a year"
    assert role.url == "https://jobs.ashbyhq.com/ramp/34413f8d-26bf-4bbc-8ade-eb309a0e2245"
    assert found.source == "Ramp's careers page on Ashby"
    assert found.source_url == "https://jobs.ashbyhq.com/ramp"


def test_a_typed_role_is_left_out_by_its_title():
    posting = Posting(company="Ramp", role="software engineer, android")
    found = open_roles("Ramp", "https://ramp.com", posting, board({ASHBY: RAMP}), no_site())
    assert [role.title for role in found.roles] == ["Software Engineer, Security, Cloud"]


def test_the_roles_own_team_comes_first_then_similar_titles_and_at_most_five():
    jobs = [job("Account Executive", "Sales", 1), job("Payroll Analyst", "Finance", 2)]
    jobs += [job(f"Designer {n}", "Design", n) for n in range(3, 8)]
    jobs += [job("Data Analyst", "Analytics", 8), job("Financial Analyst Intern", "Finance", 9)]
    posting = Posting(company="Ramp", role="Finance Intern", team="Finance")
    found = open_roles("Ramp", "", posting, board({ASHBY: {"jobs": jobs}}), no_site())
    titles = [role.title for role in found.roles]
    assert titles[:2] == ["Payroll Analyst", "Financial Analyst Intern"]  # the Finance team
    assert len(titles) == MAX_ROLES
    assert found.roles[0].pay == ""  # no pay stated: none shown


def test_no_careers_board_and_no_readable_site_gives_no_roles():
    found = open_roles("Acme", "https://acme.example", Posting(role="Intern"), board({}), no_site())
    assert found.roles == () and found.source == ""


def test_job_sources_that_cannot_be_reached_give_no_roles_instead_of_failing_the_pack():
    down = JobSearchUnavailable("down")
    slugs = ("acme",)
    answers = {
        url: down
        for slug in slugs
        for url in (
            f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?pay_transparency=true",
            f"https://api.lever.co/v0/postings/{slug}?mode=json",
            f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
            f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100",
        )
    }
    found = open_roles("Acme", "", Posting(role="Intern"), board(answers), no_site())
    assert found.roles == ()


def test_a_company_name_too_long_for_the_job_search_gives_no_roles():
    assert open_roles("A" * 90, "", Posting(role="Intern"), board({}), no_site()).roles == ()
