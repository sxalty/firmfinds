"""Reading a careers page's JSON for a posting (jobs/sources.py), with answers faked:
failures and pay periods."""

import threading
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


def test_only_two_board_answers_are_read_at_once_and_a_third_reads_the_page_instead(
    monkeypatch,
):
    # Regression: each lookup of an Ashby link downloads and parses the whole board (OpenAI's
    # is 14.5 MB of text), with no limit on how many at once, so one guest's ten lookups
    # with made-up ids could run the server out of memory and restart it.
    monkeypatch.setattr(sources, "BOARD_WAIT_SECONDS", 0.2)
    downloading, finish = threading.Barrier(3), threading.Event()
    downloads = []

    def slow_board(request, max_bytes):
        downloads.append(request.full_url)
        if len(downloads) <= 2:
            downloading.wait()
            finish.wait(timeout=5)
        return request.full_url, b'{"jobs": []}'

    monkeypatch.setattr(sources, "visit", slow_board)
    board = "https://api.ashbyhq.com/posting-api/job-board/openai"
    first_two = [threading.Thread(target=fetch_json, args=(board,)) for _ in range(2)]
    for lookup in first_two:
        lookup.start()
    downloading.wait(timeout=5)  # both are downloading

    with pytest.raises(BoardUnavailable):  # its posting's page is read instead
        fetch_json(board)
    assert len(downloads) == 2  # the third never downloaded the board

    finish.set()
    for lookup in first_two:
        lookup.join(timeout=5)
    assert fetch_json(board) == {"jobs": []}  # once they're done, a lookup reads the board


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
