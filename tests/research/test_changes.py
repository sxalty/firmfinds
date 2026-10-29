"""What changed since the last brief: only what happened since, never rewording."""

from datetime import UTC, datetime

from firmfinds.research.changes import changes_since, latest_date

SINCE = datetime(2026, 10, 21, tzinfo=UTC)


def brief(financials=(), developments=(), people=()) -> str:
    def section(title, lines):
        return f"## {title}\n\n" + "".join(f"- {line} [1]\n" for line in lines) + "\n"

    return (
        "# Acme\n\n"
        + section("Financial transparency", financials)
        + section("Recent developments", developments)
        + section("People to know", people)
    )


def lines(old, new):
    return [
        (line["kind"], line["text"])
        for section in changes_since(old, new, SINCE)
        for line in section["lines"]
    ]


def test_the_same_facts_worded_differently_are_not_a_change():
    # Regression (four Datadog briefs on 2026-10-28 listed dozens of "changes").
    old = brief(
        ["**Reported:** Revenue: Q2 2026 revenue was $1.12 billion, up 36%."],
        ["June 2026: Acquired Adaptive ML."],
        ["Olivier Pomel, CEO & Co-Founder", "Dr. Yanbing Li, Chief Product Officer"],
    )
    new = brief(
        ["**Reported:** Revenue: $1,120 million in Q2 2026, a 36% increase."],
        ["June 2026: Datadog acquired Adaptive ML, an AI startup.", "May 2025: Acquired Eppo."],
        [
            "Olivier Pomel, Co-founder and Chief Executive Officer",
            "Yanbing Li, Chief Product Officer",
        ],
    )

    assert lines(old, new) == []


def test_new_results_replace_the_old_line_in_red_and_green():
    old = brief(["Revenue: Q2 2026 revenue was $1.12 billion."])
    new = brief(["Revenue: Q3 2026 revenue was $1.21 billion."])

    assert lines(old, new) == [
        ("removed", "Revenue: Q2 2026 revenue was $1.12 billion."),
        ("added", "Revenue: Q3 2026 revenue was $1.21 billion."),
    ]


def test_only_items_dated_after_the_last_brief_are_new():
    new = brief(
        developments=[
            "October 25, 2026: Acme launched Acme AI.",
            "8 October 2026: Acme opened an office.",  # before the last brief
            "October 2026: Acme hired engineers.",  # the month isn't over yet: not sure it's new
        ]
    )

    assert lines(brief(), new) == [("added", "October 25, 2026: Acme launched Acme AI.")]


def test_a_full_date_is_not_also_read_as_the_end_of_its_month():
    # Regression: "8 October 2026" counted as October 31, so it looked like news.
    assert latest_date("8 October 2026: Acme opened an office.").isoformat() == "2026-10-08"


def test_guidance_is_dated_by_when_it_was_given_not_the_year_it_forecasts():
    old = brief(
        ["Outlook: Guidance issued August 6, 2026 expects $4.45 billion for fiscal year 2026."]
    )
    new = brief(["Outlook: Datadog guided for fiscal year 2026 revenue of $4.06 billion."])

    assert lines(old, new) == []


def test_leaders_who_join_leave_or_change_title_are_shown_but_not_vice_presidents():
    old = brief(
        people=[
            "Jane Doe, Chief Financial Officer",
            "John Gray, Senior Vice President of Alliances",
        ]
    )
    new = brief(people=["Jane Doe, Chief Operating Officer", "Sam Roe, CTO"])

    assert lines(old, new) == [
        ("removed", "Jane Doe, Chief Financial Officer"),
        ("added", "Jane Doe, Chief Operating Officer"),
        ("added", "Sam Roe, CTO"),
    ]
