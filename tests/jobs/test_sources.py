"""The job sources, with their answers faked: Himalayas and companies' careers pages."""

import io
import json
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from firmfinds.jobs import sources
from firmfinds.jobs.finder import clean_job_criteria
from firmfinds.jobs.sources import (
    JobSearchUnavailable,
    NotFound,
    board_slugs,
    fetch_json,
    find_jobs,
    himalayas_url,
    jobs_from_greenhouse,
)

HIMALAYAS_JOB = {
    "title": "Data  Analyst",
    "companyName": "Northwind",
    "minSalary": "75000",
    "maxSalary": "95000",
    "currency": "USD",
    "salaryPeriod": "annual",
    "seniority": ["Entry-level"],
    "locationRestrictions": ["United States"],
    "employmentType": "Full Time",
    "parentCategories": ["Data Science"],
    "excerpt": "Build dashboards.",
    "pubDate": 1792915688,
    "applicationLink": "https://himalayas.app/companies/northwind/jobs/data-analyst",
}
ASHBY_BOARD = {
    "jobs": [
        {
            "title": "Security Engineer",
            "employmentType": "FullTime",
            "location": "New York, NY",
            "isRemote": True,
            "isListed": True,
            "department": "Engineering",
            "publishedAt": "2026-04-07T17:12:35+00:00",
            "jobUrl": "https://jobs.ashbyhq.com/ramp/1",
            "descriptionPlain": "Keep Ramp safe.",
            "compensation": {
                "compensationTiers": [
                    {
                        "components": [
                            {"compensationType": "EquityPercentage", "interval": "NONE"},
                            {
                                "compensationType": "Salary",
                                "interval": "1 YEAR",
                                "currencyCode": "USD",
                                "minValue": 211400,
                                "maxValue": 290600,
                            },
                        ]
                    }
                ]
            },
        }
    ]
}
GREENHOUSE_BOARD = {
    "jobs": [
        {
            "title": "Chief Legal Officer",
            "company_name": "RAMP",
            "location": {"name": "Dublin"},
            "absolute_url": "https://job-boards.greenhouse.io/ramp/jobs/1",
            "pay_input_ranges": [],
        }
    ]
}


def fake_fetch(answers: dict[str, object]):
    """Answers by address prefix; any other address is a careers page that doesn't exist."""
    asked = []

    def fetch(url: str):
        asked.append(url)
        for prefix, answer in answers.items():
            if url.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise NotFound(url)

    fetch.asked = asked  # type: ignore[attr-defined]
    return fetch


def test_remote_search_asks_himalayas_for_the_field_country_and_level():
    url = urlsplit(himalayas_url(clean_job_criteria("Data analyst", level="entry"), 1))

    assert (url.netloc, url.path) == ("himalayas.app", "/jobs/api/search")
    assert parse_qs(url.query) == {
        "q": ["Data analyst"],
        "country": ["US"],
        "seniority": ["Entry-level"],
    }


def test_himalayas_jobs_keep_their_salary_level_and_apply_link():
    fetch = fake_fetch({"https://himalayas.app/": {"jobs": [HIMALAYAS_JOB]}})

    found = find_jobs(clean_job_criteria("Data analyst"), fetch)

    assert found.source == "Himalayas"
    assert len(found.jobs) == 1  # the same job on two pages is listed once
    job = found.jobs[0]
    assert (job.title, job.company, job.location) == (
        "Data Analyst",
        "Northwind",
        "Remote (United States)",
    )
    assert (job.salary_min, job.salary_max, job.currency) == (75000.0, 95000.0, "USD")
    assert job.seniority == "entry"
    assert job.apply_url == HIMALAYAS_JOB["applicationLink"]  # Himalayas' terms require it


def test_himalayas_jobs_named_for_the_field_come_first_and_the_rest_stay():
    # Debug round (2026-11-01): Himalayas also searches descriptions, so "data analyst"
    # listed behavior analysts above data analysts.
    behavior = HIMALAYAS_JOB | {
        "title": "Board Certified Behavior Analyst",
        "parentCategories": ["Healthcare"],
        "applicationLink": "https://jobs.example/bcba",
    }
    data = HIMALAYAS_JOB | {
        "title": "Senior Data Analyst",
        "applicationLink": "https://jobs.example/da",
    }
    fetch = fake_fetch({"https://himalayas.app/": {"jobs": [behavior, data]}})

    found = find_jobs(clean_job_criteria("Data analyst"), fetch)

    assert [job.title for job in found.jobs] == [
        "Senior Data Analyst",
        "Board Certified Behavior Analyst",
    ]


def test_a_job_without_an_https_link_to_apply_is_dropped():
    bad = HIMALAYAS_JOB | {"applicationLink": "javascript:alert(1)"}
    fetch = fake_fetch({"https://himalayas.app/": {"jobs": [bad]}})

    assert find_jobs(clean_job_criteria("Data analyst"), fetch).jobs == []


def test_careers_page_names_come_from_the_website_and_the_company_name():
    assert board_slugs("Acme Rocket Co", "") == ["acme", "acmerocket", "acme-rocket"]
    assert board_slugs("Palantir Technologies", "https://www.palantir.com") == ["palantir"]
    assert board_slugs("Datadog, Inc.", "datadoghq.com") == ["datadoghq", "datadog"]
    # Only letters, digits and hyphens reach an address, whatever was typed.
    assert all(slug.replace("-", "").isalnum() for slug in board_slugs("../../etc/passwd?x=1#", ""))


def test_two_companies_with_one_name_the_larger_careers_page_wins():
    fetch = fake_fetch(
        {
            "https://boards-api.greenhouse.io/v1/boards/ramp/": GREENHOUSE_BOARD,
            "https://api.ashbyhq.com/posting-api/job-board/ramp": {"jobs": ASHBY_BOARD["jobs"] * 2},
        }
    )

    found = find_jobs(clean_job_criteria(company="Ramp"), fetch)

    assert found.source == "Ramp's careers page on Ashby"
    assert found.source_url == "https://jobs.ashbyhq.com/ramp"
    job = found.jobs[0]
    assert (job.company, job.location, job.contract) == (
        "Ramp",
        "New York, NY · Remote",
        "Full Time",
    )
    assert (job.salary_min, job.salary_max, job.currency) == (211400.0, 290600.0, "USD")


def test_a_careers_page_on_the_companys_own_website_wins_over_a_bigger_one():
    own = {
        "jobs": [
            GREENHOUSE_BOARD["jobs"][0]
            | {"absolute_url": "https://careers.airbnb.com/positions/1", "company_name": "Airbnb"}
        ]
    }
    fetch = fake_fetch(
        {
            "https://boards-api.greenhouse.io/v1/boards/airbnb/": own,
            "https://api.ashbyhq.com/posting-api/job-board/airbnb": {
                "jobs": ASHBY_BOARD["jobs"] * 5
            },
        }
    )

    found = find_jobs(clean_job_criteria(company="Airbnb", website="airbnb.com"), fetch)

    assert found.source == "Airbnb's careers page on Greenhouse"


def test_lever_jobs_are_read_with_their_yearly_salary():
    lever = [
        {
            "text": "Backend Engineer",
            "hostedUrl": "https://jobs.lever.co/palantir/1",
            "categories": {"location": "London", "commitment": "Full-time", "team": "Dev"},
            "salaryRange": {"currency": "GBP", "interval": "per-year-salary", "min": 1, "max": 2},
            "createdAt": 1786469891368,
        }
    ]
    fetch = fake_fetch({"https://api.lever.co/v0/postings/palantir": lever})

    job = find_jobs(clean_job_criteria(company="Palantir"), fetch).jobs[0]

    assert (job.title, job.location, job.currency, job.salary_max) == (
        "Backend Engineer",
        "London",
        "GBP",
        2.0,
    )
    assert job.posted.startswith("2026-")


def test_a_company_without_a_careers_page_is_reported_not_as_an_error():
    found = find_jobs(clean_job_criteria(company="Zzqqxx"), fake_fetch({}))

    assert found.found_company is False and found.jobs == []


def test_when_no_careers_service_answers_the_search_says_so():
    down = JobSearchUnavailable(sources.UNREACHABLE)
    fetch = fake_fetch({"https://": down})

    with pytest.raises(JobSearchUnavailable, match="Couldn't reach"):
        find_jobs(clean_job_criteria(company="Ramp"), fetch)


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_answers_are_kept_for_a_while_so_the_shared_allowance_lasts(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        calls.append(request.full_url)
        return Answer(json.dumps({"jobs": []}).encode())

    monkeypatch.setattr(sources.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(sources, "cache", {})

    fetch_json("https://himalayas.app/jobs/api/search?q=kept")
    fetch_json("https://himalayas.app/jobs/api/search?q=kept")

    assert len(calls) == 1


@pytest.mark.parametrize(
    "code, raised, message",
    [
        (404, NotFound, "himalayas"),
        (429, JobSearchUnavailable, "busy"),
        (500, JobSearchUnavailable, "Couldn't reach"),
    ],
)
def test_source_failures_are_explained_in_plain_words(monkeypatch, code, raised, message):
    def fail(*_, **__):
        raise urllib.error.HTTPError("https://himalayas.app", code, "no", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(sources.urllib.request, "urlopen", fail)
    monkeypatch.setattr(sources, "cache", {})

    with pytest.raises(raised, match=message):
        fetch_json(f"https://himalayas.app/jobs/api/search?q={code}")


def test_old_answers_are_removed_when_a_new_one_is_kept(monkeypatch):
    monkeypatch.setattr(sources, "cache", {"old": (-(10.0**9), {}, 10)})

    sources.keep_answer("new", {}, 10)

    assert list(sources.cache) == ["new"]


def test_kept_answers_never_add_up_to_more_than_the_limit(monkeypatch):
    """Regression (sweep, 2026-11-06): 13 real careers pages added 91 MB and nothing was
    ever removed, so about 30 could fill the free server's memory."""
    monkeypatch.setattr(sources, "cache", {})
    monkeypatch.setattr(sources, "MAX_CACHED_BYTES", 100)

    for name in ("first", "second", "third"):
        sources.keep_answer(name, {}, 40)

    assert list(sources.cache) == ["second", "third"]


def greenhouse_job(**pay) -> dict:
    return {
        "title": "Data Analyst",
        "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1",
        "pay_input_ranges": [{"currency_type": "USD", **pay}],
    }


@pytest.mark.parametrize(
    "pay, period",
    [
        ({"min_cents": 5400, "max_cents": 6000, "title": "SF Bay Area Hourly Rate"}, "hour"),
        ({"min_cents": 5400, "max_cents": 6000, "title": "Pay", "blurb": "$54 per hour"}, "hour"),
        ({"min_cents": 900000, "max_cents": 1600000, "title": "Base Pay (Monthly)"}, "month"),
        ({"min_cents": 120000, "max_cents": 120000, "title": "Base Pay (Weekly)"}, "week"),
    ],
)
def test_greenhouse_pay_shows_with_its_own_period(pay, period):
    """Regression (sweep, 2026-11-06): interns' $54-$60 an hour showed as "a year"."""
    found = jobs_from_greenhouse({"jobs": [greenhouse_job(**pay)]})[0]

    assert found.pay_period == period
    assert found.salary_max == pay["max_cents"] / 100


@pytest.mark.parametrize(
    "pay",
    [
        {"min_cents": 5400, "max_cents": 6000, "title": "Pay range"},  # no period stated
        {"min_cents": 19000, "max_cents": 25560, "title": "Zone 2", "blurb": "Hourly staff get…"},
        {"min_cents": 5400, "max_cents": 6000, "title": "Annual base salary", "blurb": "hourly"},
        {"min_cents": 100, "max_cents": 100, "title": "Pay", "blurb": "per hour"},
        {"min_cents": 20000000, "max_cents": 30590000, "title": "SF Bay Area Hourly Rate"},
    ],
)
def test_greenhouse_pay_whose_period_cannot_be_told_is_not_stated(pay):
    """Some boards give yearly pay in thousands: "255.6" isn't dollars an hour."""
    found = jobs_from_greenhouse({"jobs": [greenhouse_job(**pay)]})[0]

    assert (found.salary_min, found.salary_max, found.currency) == (None, None, "")


@pytest.mark.parametrize(
    "words, period",
    [
        ("per-hour-wage", "hour"),
        ("per-year-salary", "year"),
        ("1 HOUR", "hour"),
        ("1 YEAR", "year"),
        ("hourly", "hour"),
        ("annual", "year"),
        ("monthly", "month"),
        ("bi-week-salary", None),
        ("2 WEEK", None),
        ("", None),
    ],
)
def test_each_sources_pay_period_is_understood(words, period):
    assert sources.pay_period(words) == period


def test_greenhouse_yearly_pay_is_kept():
    pay = {"min_cents": 9000000, "max_cents": 12000000, "title": "US Base Salary"}

    found = jobs_from_greenhouse({"jobs": [greenhouse_job(**pay)]})[0]

    assert (found.salary_min, found.salary_max, found.currency) == (90000.0, 120000.0, "USD")
