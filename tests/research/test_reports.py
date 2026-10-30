"""Readers' problem reports on a brief's lines (research/reports.py)."""

import pytest

from firmfinds.research.reports import MAX_NOTE, BadReport, clean_report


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
