"""The quality dashboard's run summaries and figures (research/run_stats.py)."""

from datetime import UTC, datetime, timedelta

from firmfinds.prep.pack import Line, Pack, Talk, TalkLine
from firmfinds.prep.posting import Posting
from firmfinds.research.run_stats import (
    MemoryRunStats,
    backups_used,
    dashboard_data,
    new_briefs_left,
    refused_summary,
    run_summary,
    sheet_summary,
)

NOW = datetime(2026, 10, 30, 12, tzinfo=UTC)
BRIEF = """# Acme

## TL;DR

- Acme builds rockets. [1]

## Financial transparency

- **Reported:** Revenue: $12 million in 2025. [2]
- **Not found in sources:** Funding: not found in the sources checked

## Growth potential (analysis, not established fact)

- **Analysis:** Could grow abroad. [1]

## Reliability notes

- Removed by fact check: tldr: no source for "Acme is loved."
- Removed by fact check: financials: 40 not found
"""


def log(started: datetime, **steps_output) -> dict:
    steps = [
        {"name": "1 fetch_profile", "output": steps_output.get("profile", "5 pages read")},
        {"name": "2 plan_queries", "output": steps_output.get("plan", "Acme news")},
        {"name": "5 extract_sources", "free_reads": 7},
        {"name": "6 analyst (people)", "model": "qwen3.8-flash", "free_reads": 1},
        {"name": "7 write_brief", "model": steps_output.get("writer", "qwen3.6-35b-a3b")},
        {"name": "9 fact_check", "error": steps_output.get("error", "")},
    ]
    totals = {"seconds": 61.5, "tavily_credits": 11, "ai_calls": 18, "ai_tokens": 150_000}
    return {"label": "Acme", "started": started.isoformat(), "totals": totals, "steps": steps}


def test_a_run_is_summed_up_with_its_cost_and_quality():
    summary = run_summary(log(NOW, writer="beam-1.0", error="Timeout"), BRIEF)

    assert summary["company"] == "Acme" and summary["mode"] == "full"
    assert (summary["tavily_credits"], summary["free_reads"], summary["tokens"]) == (11, 8, 150_000)
    assert summary["removed_claims"] == 2
    assert summary["bullets"] == 2  # facts only: not "not found" lines or analysis
    assert summary["backup_models"] == ["beam-1.0"]
    assert summary["errors"] == 1


def test_a_jobs_first_model_is_not_a_backup_even_if_another_job_backs_up_with_it():
    steps = [
        {"name": "9 fact_check", "model": "beam-1.0"},  # the fact-checker's main model
        {"name": "A2 answer", "model": "beam-1.0"},  # Ask's main model
        {"name": "6 analyst (people)", "model": "qwen3.8-flash"},
        {"name": "7 write_brief", "model": "qwen3.6-35b-a3b"},
        {"name": "5 extract_sources"},  # no AI in this step
    ]

    assert backups_used(steps) == []
    assert backups_used([{"name": "9 fact_check", "model": "qwen3.6-35b-a3b"}]) == [
        "qwen3.6-35b-a3b"
    ]
    assert backups_used([{"name": "6 analyst (people)", "model": "qwen3.6-35b-a3b"}]) == [
        "qwen3.6-35b-a3b"
    ]


def test_new_briefs_left_stops_at_the_credit_reserve():
    assert new_briefs_left(476, 100) == 34
    assert new_briefs_left(100, 100) == 0
    assert new_briefs_left(40, 100) == 0  # below the reserve is none left, not negative
    assert new_briefs_left(None, 100) is None  # Tavily couldn't be read


def test_the_dashboard_shows_each_jobs_models():
    data = dashboard_data(MemoryRunStats(), NOW, credits_left=476, credit_reserve=100)

    checker = next(row for row in data["models"] if row["job"] == "Fact-checker")
    assert checker["main"] == "beam-1.0" and "beam-1.0" not in checker["backups"]
    assert data["credit_reserve"] == 100 and data["days"] == 7


def test_the_mode_says_how_the_run_searched():
    update = run_summary(log(NOW, profile="skipped: updating the last brief"), BRIEF)
    saved = run_summary(log(NOW, plan="Acme news; reused 9 saved links for ['people']"), BRIEF)

    assert (update["mode"], saved["mode"]) == ("update", "saved links")


def test_the_dashboard_carries_the_limits_it_is_given():
    """The limits come from accounts/usage.py; with none given, it has an empty list."""
    stats = MemoryRunStats()
    row = {"name": "Research for everyone", "ok": False, "detail": "Paused."}

    assert dashboard_data(stats, NOW, 500, 0)["limits"] == []
    assert dashboard_data(stats, NOW, 50, 0, limits=[row])["limits"] == [row]


# ----- Prep sheets (2026-11-18) -----


def pack(**changes) -> Pack:
    """A sheet for a Greenhouse posting that states pay and skills but no team, location or
    deadline, with one talking point, two questions, and one item left out."""
    posting = Posting(
        company="Acme",
        role="Data Analyst Intern",
        skills=("SQL",),
        pay_min=30,
        link="https://boards.greenhouse.io/acme/jobs/1",
        read_from="Greenhouse",
    )
    fact = Line("Acme sells monitoring software.", (1,))
    talk = Talk(
        talking_points=[TalkLine("Monitoring matters to me.", (fact,))],
        recruiter_questions=[TalkLine("What does the interview look like?")],
        manager_questions=[TalkLine("What would a first month look like?")],
        dropped=["Acme is the biggest (no cited fact)"],
    )
    fields = {
        "company": "Acme",
        "website": "https://acme.example",
        "posting": posting,
        "does": [fact],
        "money": [],
        "growth": [],
        "analysis": "",
        "news": [],
        "people": [],
        "people_fit_team": True,
        "talk": talk,
        "values": [Line("Ownership: act like an owner", (2,))],
        "interview": [],
        "page_quotes": {},
        "pages_checked": True,
        "notes": [],
        "sources": {1: "About — https://acme.example"},
        "made": NOW,
    }
    return Pack(**(fields | changes))


def sheet(days_ago: float = 0, **changes) -> dict:
    return sheet_summary(log(NOW - timedelta(days=days_ago)), pack(), "list", "new") | changes


def test_a_sheet_is_summed_up_with_where_its_posting_and_website_came_from():
    summary = sheet_summary(log(NOW, error="Timeout"), pack(), "lookup", "update")

    assert summary["kind"] == "sheet" and summary["company"] == "Acme"
    assert (summary["source"], summary["site"]) == ("Greenhouse", "boards.greenhouse.io")
    assert (summary["found_by"], summary["brief"]) == ("lookup", "update")
    assert summary["fields"] == ["Skills", "Pay"]
    assert (summary["points"], summary["questions"], summary["dropped"]) == (1, 2, 1)
    assert summary["empty_sections"] == 5  # money, growth, news, people, likely questions
    assert (summary["values"], summary["interview_steps"]) == (1, 0)
    assert summary["errors"] == 1
    assert (summary["tavily_credits"], summary["seconds"]) == (11, 61.5)
    assert "user" not in summary  # never who built it


def test_sheets_from_before_values_were_looked_for_do_not_lower_their_share():
    old = sheet(days_ago=1) | {"values": None, "interview_steps": None}
    for key in ("values", "interview_steps"):
        old.pop(key)
    store = MemoryRunStats()
    for row in (old, sheet()):
        store.add(row)

    quality = dashboard_data(store, NOW, credits_left=476, credit_reserve=15)["quality"]

    assert quality["values_share"] == 1.0  # the one sheet that looked found values


def test_unknown_values_from_the_page_are_not_kept_as_they_came():
    """`found_by` comes from the page, so only the known answers are kept."""
    odd = sheet_summary(log(NOW), pack(), "<script>", "weird")

    assert (odd["found_by"], odd["brief"]) == ("typed", "new")


def test_a_refused_posting_keeps_only_its_site():
    when = NOW
    refused = refused_summary("https://www.linkedin.com/jobs/view/123?trk=abc", when)

    assert refused == {
        "kind": "refused",
        "started_at": when.isoformat(),
        "company": "linkedin.com",
        "site": "linkedin.com",
        "reason": "unreadable",
    }
    assert refused_summary("", when, failed=True)["site"] == "pasted text"


def test_the_dashboard_compares_a_period_with_the_one_before():
    stats = MemoryRunStats()
    for days_ago, seconds in ((0, 40), (1, 60), (2, 80), (9, 50)):
        stats.add(sheet(days_ago, seconds=seconds))
    stats.add(sheet(0.5, errors=2))
    stats.add(refused_summary("https://www.linkedin.com/jobs/view/1", NOW - timedelta(hours=2)))
    stats.add(run_summary(log(NOW), BRIEF))  # a brief's own summary isn't a sheet

    data = dashboard_data(stats, NOW, credits_left=476, credit_reserve=100)

    assert data["days"] == 7 and len(data["per_day"]) == 7
    assert data["now"]["sheets"] == 4 and data["before"]["sheets"] == 1
    assert data["now"]["failures"] == 2  # one sheet with a failed step, one refused posting
    assert data["now"]["median_seconds"] == 60.8 and data["now"]["slowest_seconds"] == 80
    assert data["refused_sites"] == [{"site": "linkedin.com", "count": 1}]
    assert data["sources"] == [{"name": "Greenhouse", "sheets": 4}]
    assert data["found_by"][1] == {"how": "list", "sheets": 4}
    assert data["credits_per_sheet"] == 11 and data["sheets_left"] == 34
    assert data["quality"]["fields"][2] == {"field": "Pay", "share": 1.0}
    assert data["cost"] == [{"brief": "new", "sheets": 4, "credits": 11, "seconds": 60.4}]
    assert data["recent"][0]["started_at"] >= data["recent"][-1]["started_at"]


def test_the_dashboard_offers_7_14_and_30_days_and_falls_back_to_7():
    stats = MemoryRunStats()
    stats.add(sheet(20))

    assert dashboard_data(stats, NOW, 500, days=30)["now"]["sheets"] == 1
    assert dashboard_data(stats, NOW, 500, days=14)["before"]["sheets"] == 1
    assert dashboard_data(stats, NOW, 500, days=3)["days"] == 7
    assert len(dashboard_data(stats, NOW, 500, days=30)["per_day"]) == 30
