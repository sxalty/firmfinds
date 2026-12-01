"""Reading a careers page's JSON for a posting (jobs/sources.py), with answers faked:
the cache, failures, and pay periods. Listing a company's other open roles was removed
with them from prep sheets (2026-11-19)."""

import io
import json
import urllib.error

import pytest

from firmfinds.jobs import sources
from firmfinds.jobs.sources import BoardUnavailable, fetch_json, greenhouse_pay_period


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_answers_are_kept_for_a_while_so_a_sheet_built_again_asks_nothing_twice(monkeypatch):
    calls = []

    def urlopen(request, timeout):
        calls.append(request.full_url)
        return Answer(json.dumps({"jobs": []}).encode())

    monkeypatch.setattr(sources, "open_public_page", urlopen)
    monkeypatch.setattr(sources, "cache", {})

    fetch_json("https://api.greenhouse.io/v1/boards/kept/jobs")
    fetch_json("https://api.greenhouse.io/v1/boards/kept/jobs")

    assert len(calls) == 1


@pytest.mark.parametrize("code", [404, 429, 500])
def test_a_board_that_refuses_is_unavailable_so_the_page_is_read_instead(monkeypatch, code):
    def fail(*_, **__):
        raise urllib.error.HTTPError("https://api.greenhouse.io", code, "no", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(sources, "open_public_page", fail)
    monkeypatch.setattr(sources, "cache", {})

    with pytest.raises(BoardUnavailable):
        fetch_json(f"https://api.greenhouse.io/v1/boards/b{code}/jobs")


def test_an_answer_that_is_not_json_is_unavailable_and_not_kept(monkeypatch):
    monkeypatch.setattr(sources, "open_public_page", lambda request, timeout: Answer(b"<html>"))
    monkeypatch.setattr(sources, "cache", {})

    with pytest.raises(BoardUnavailable):
        fetch_json("https://api.greenhouse.io/v1/boards/broken/jobs")
    assert sources.cache == {}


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


@pytest.mark.parametrize(
    "pay, period",
    [
        ({"min_cents": 5400, "max_cents": 6000, "title": "SF Bay Area Hourly Rate"}, "hour"),
        ({"min_cents": 5400, "max_cents": 6000, "title": "Pay", "blurb": "$54 per hour"}, "hour"),
        ({"min_cents": 900000, "max_cents": 1600000, "title": "Base Pay (Monthly)"}, "month"),
        ({"min_cents": 120000, "max_cents": 120000, "title": "Base Pay (Weekly)"}, "week"),
        # Regression (debug round, 2026-11-21): $2,000 every two weeks showed as "a year",
        # and twice a month as "a month".
        ({"min_cents": 200000, "max_cents": 240000, "title": "Bi-Weekly Pay"}, "two weeks"),
        ({"min_cents": 250000, "max_cents": 250000, "title": "Semi-Monthly Salary"}, "half month"),
    ],
)
def test_greenhouse_pay_shows_with_its_own_period(pay, period):
    """Regression (sweep, 2026-11-06): interns' $54-$60 an hour showed as "a year"."""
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


def test_greenhouse_yearly_pay_is_kept():
    pay = {"min_cents": 9000000, "max_cents": 12000000, "title": "US Base Salary"}

    assert greenhouse_pay_period(pay) == "year"
