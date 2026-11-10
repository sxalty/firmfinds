"""Readers' problem reports on a brief's lines (research/reports.py)."""

from datetime import UTC, datetime, timedelta

import pytest

from firmfinds.research.reports import (
    MAX_NOTE,
    REPORTS_PER_DAY_ALL,
    REPORTS_PER_HOUR_ALL,
    BadReport,
    MemoryReports,
    add_report,
    clean_report,
)


def test_a_report_is_trimmed_and_kept_whole():
    report = clean_report("  Datadog ", "Revenue:  $3.43 billion [1]", "outdated", " old ")

    assert report == {
        "company": "Datadog",
        "line": "Revenue: $3.43 billion [1]",
        "reason": "outdated",
        "note": "old",
    }


@pytest.mark.parametrize(
    "company, line, reason, note, says",
    [
        ("", "A line", "wrong", "", "Which brief"),
        ("Datadog", "", "wrong", "", "choose the line"),
        ("Datadog", "A line", "hacked", "", "choose what's wrong"),
        ("Datadog", "A line", "wrong", "x" * (MAX_NOTE + 1), "under 500"),
    ],
)
def test_a_report_the_form_shouldnt_send_is_refused_in_plain_words(
    company, line, reason, note, says
):
    with pytest.raises(BadReport, match=says):
        clean_report(company, line, reason, note)


# ----- Everyone's reports together (security cycle, 2026-11-09) -----

REPORT = {"company": "Datadog", "line": "A line", "reason": "wrong", "note": ""}
NOW = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


def reports_sent(hours_ago: list[float]) -> MemoryReports:
    """A store already holding one report from each of these times before NOW."""
    rows = [REPORT | {"created_at": (NOW - timedelta(hours=h)).isoformat()} for h in hours_ago]
    return MemoryReports(rows=rows)


def test_a_report_is_saved_while_everyone_is_under_the_limits():
    store = reports_sent([0.5] * (REPORTS_PER_HOUR_ALL - 1))

    assert add_report(store, REPORT, NOW) is True
    assert len(store.rows) == REPORTS_PER_HOUR_ALL


def test_the_hours_limit_for_everyone_refuses_the_next_report_and_saves_nothing():
    store = reports_sent([0.5] * REPORTS_PER_HOUR_ALL)

    assert add_report(store, REPORT, NOW) is False
    assert len(store.rows) == REPORTS_PER_HOUR_ALL


def test_the_days_limit_holds_against_a_slow_steady_stream():
    # Spread over 20 hours, so no single hour is full.
    spread = [20 * n / REPORTS_PER_DAY_ALL + 0.01 for n in range(REPORTS_PER_DAY_ALL)]
    store = reports_sent(spread)

    assert store.count_since(NOW - timedelta(hours=1)) < REPORTS_PER_HOUR_ALL
    assert add_report(store, REPORT, NOW) is False


def test_reports_older_than_a_day_no_longer_count():
    store = reports_sent([25] * REPORTS_PER_DAY_ALL)

    assert add_report(store, REPORT, NOW) is True
