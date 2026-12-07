"""Reading a careers page's JSON for a posting (jobs/sources.py), with answers faked:
failures and pay periods."""

import urllib.error

import pytest

from firmfinds.jobs import sources
from firmfinds.jobs.sources import (
    BoardUnavailable,
    PostingGone,
    fetch_json,
    greenhouse_pay_period,
)


def failing_with(monkeypatch, code: int) -> None:
    def fail(*_, **__):
        raise urllib.error.HTTPError("https://api.greenhouse.io", code, "no", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(sources, "visit", fail)


@pytest.mark.parametrize("code", [429, 500])
def test_a_busy_or_failing_board_is_unavailable_not_a_closed_posting(monkeypatch, code):
    failing_with(monkeypatch, code)

    with pytest.raises(BoardUnavailable) as raised:
        fetch_json(f"https://api.greenhouse.io/v1/boards/b{code}/jobs")
    assert not isinstance(raised.value, PostingGone)  # a busy board never says "closed"


@pytest.mark.parametrize("code", [404, 410])
def test_a_board_that_has_no_such_job_says_the_posting_is_gone(monkeypatch, code):
    failing_with(monkeypatch, code)

    with pytest.raises(PostingGone):
        fetch_json(f"https://api.greenhouse.io/v1/boards/b{code}/jobs")


def test_an_answer_that_is_not_json_is_unavailable(monkeypatch):
    monkeypatch.setattr(sources, "visit", lambda request, max_bytes: (request.full_url, b"<html>"))

    with pytest.raises(BoardUnavailable):
        fetch_json("https://api.greenhouse.io/v1/boards/broken/jobs")


@pytest.mark.parametrize(
    "pay, period",
    [
        ({"min_cents": 5400, "max_cents": 6000, "title": "SF Bay Area Hourly Rate"}, "hour"),
        ({"min_cents": 5400, "max_cents": 6000, "title": "Pay", "blurb": "$54 per hour"}, "hour"),
        ({"min_cents": 900000, "max_cents": 1600000, "title": "Base Pay (Monthly)"}, "month"),
        ({"min_cents": 120000, "max_cents": 120000, "title": "Base Pay (Weekly)"}, "week"),
        # Regression: $2,000 every two weeks showed as "a year",
        # and twice a month as "a month".
        ({"min_cents": 200000, "max_cents": 240000, "title": "Bi-Weekly Pay"}, "two weeks"),
        ({"min_cents": 250000, "max_cents": 250000, "title": "Semi-Monthly Salary"}, "half month"),
        ({"min_cents": 9000000, "max_cents": 12000000, "title": "US Base Salary"}, "year"),
    ],
)
def test_greenhouse_pay_shows_with_its_own_period(pay, period):
    """Regression: interns' $54-$60 an hour showed as "a year"."""
    assert greenhouse_pay_period(pay) == period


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
    assert greenhouse_pay_period(pay) is None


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
        ("bi-week-salary", "two weeks"),
        ("BIWEEKLY", "two weeks"),
        ("semi-monthly", "half month"),
        ("bi-monthly", None),  # every two months, or twice a month: it can't be told
        ("semi-annual", None),
        ("2 WEEK", None),
        ("", None),
    ],
)
def test_each_sources_pay_period_is_understood(words, period):
    assert sources.pay_period(words) == period
