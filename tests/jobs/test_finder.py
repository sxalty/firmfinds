"""Job finder: the input checks, levels and salaries, and what the page receives."""

import pytest

from firmfinds.jobs.finder import Found, Job, clean_job_criteria, jobs_result, title_level
from firmfinds.research.graph import InvalidInput


def job(title: str, **changes) -> Job:
    fields = {
        "title": title,
        "company": "Northwind Analytics",
        "location": "Remote (United States)",
        "salary_min": 60000.0,
        "salary_max": 70000.0,
        "currency": "USD",
        "seniority": None,
        "posted": "2026-10-20T09:00:00+00:00",
        "contract": "Full Time",
        "category": "Data Science",
        "description": "Build dashboards.",
        "apply_url": "https://himalayas.app/companies/northwind/jobs/1",
    }
    return Job(**(fields | changes))


def found(*jobs: Job) -> Found:
    return Found(list(jobs), "Himalayas", "https://himalayas.app")


@pytest.mark.parametrize(
    "title, level",
    [
        ("Senior Data Analyst", "senior"),
        ("Sr. Software Engineer", "senior"),
        ("Lead Nurse", "senior"),
        ("Staff Software Engineer", "senior"),
        ("Data Engineer III", "senior"),
        ("Graduate Data Analyst", "entry"),
        ("Marketing Intern", "entry"),
        ("Entry-Level Accountant", "entry"),
        ("Junior Developer", "junior"),
        ("Associate Product Manager", "junior"),
        ("Data Analyst I", "junior"),
        # "Staff" is a level only for engineering-type roles: a staff nurse isn't senior.
        ("Staff Nurse", None),
        ("Data Analyst", None),
        ("Analyst - Internal Audit", None),
    ],
)
def test_the_level_is_read_from_the_title(title, level):
    assert title_level(title) == level


def test_a_chosen_level_lists_matches_first_then_jobs_that_do_not_say():
    criteria = clean_job_criteria("Data analyst", level="entry")
    jobs = [
        job("Senior Data Analyst"),
        job("Data Analyst"),
        job("Graduate Data Analyst"),
        job("Analyst, Growth", seniority="entry"),  # the level Himalayas gives
    ]

    result = jobs_result(criteria, found(*jobs))

    assert [card["title"] for card in result["jobs"]] == [
        "Graduate Data Analyst",
        "Analyst, Growth",
    ]
    assert [card["title"] for card in result["not_stated"]] == ["Data Analyst"]
    assert result["criteria"] == "Data analyst · remote, open to United States · Entry level"


def test_a_salary_range_keeps_overlapping_pay_and_lists_unstated_pay_after():
    criteria = clean_job_criteria("Data analyst", salary_min="60000", salary_max="80000")
    jobs = [
        job("In range", salary_min=75000.0, salary_max=95000.0),
        job("Too low", salary_min=30000.0, salary_max=45000.0),
        job("No salary", salary_min=None, salary_max=None, currency=""),
        job("Other currency", currency="EUR"),
    ]

    result = jobs_result(criteria, found(*jobs))

    assert [card["title"] for card in result["jobs"]] == ["In range"]
    assert [card["title"] for card in result["not_stated"]] == ["No salary", "Other currency"]


def test_a_company_search_keeps_jobs_whose_title_or_team_has_every_word_of_the_field():
    criteria = clean_job_criteria("data analyst", company="Ramp")
    jobs = [
        job("Senior Analyst, Data Platform"),
        job("Analyst", category="Data"),
        job("Data Engineer"),
    ]

    result = jobs_result(criteria, Found(jobs, "Ramp's careers page on Ashby", "https://x.example"))

    assert [card["title"] for card in result["jobs"]] == [
        "Senior Analyst, Data Platform",
        "Analyst",
    ]
    assert result["criteria"] == "data analyst · at Ramp"
    assert result["source"] == "Ramp's careers page on Ashby"


def test_each_card_links_to_apply_and_to_a_linkedin_search_for_the_company():
    result = jobs_result(clean_job_criteria("Data analyst"), found(job("Data Analyst")))

    card = result["jobs"][0]
    assert card["apply_url"] == "https://himalayas.app/companies/northwind/jobs/1"
    assert card["linkedin_url"] == (
        "https://www.linkedin.com/search/results/companies/?keywords=Northwind+Analytics"
    )


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"field": "  "}, "Enter a field or job title, or a company."),
        ({"field": "x" * 81}, "under 80 characters"),
        ({"company": "x" * 81}, "under 80 characters"),
        ({"field": "Nurse", "country": "zz"}, "Pick a country"),
        ({"field": "Nurse", "salary_min": "-5"}, "Pick a salary range"),
        ({"field": "Nurse", "salary_min": "90000", "salary_max": "40000"}, "lowest salary"),
        ({"field": "Nurse", "level": "wizard"}, "Pick a level"),
        ({"field": "Nurse", "level": "mid"}, "Pick a level"),
    ],
)
def test_bad_input_is_explained(arguments, message):
    with pytest.raises(InvalidInput, match=message):
        clean_job_criteria(**arguments)


def test_a_company_alone_is_enough_to_search():
    criteria = clean_job_criteria(company="  Ramp ")

    assert (criteria.field, criteria.company) == ("", "Ramp")
