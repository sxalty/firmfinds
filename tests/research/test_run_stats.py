"""The quality dashboard's run summaries and figures (research/run_stats.py)."""

from datetime import UTC, datetime, timedelta

from firmfinds.research.run_stats import (
    MemoryRunStats,
    backups_used,
    dashboard_data,
    new_briefs_left,
    run_summary,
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
    summary = run_summary(log(NOW, writer="beam-1.0", error="Timeout"), BRIEF, {"accuracy": 4})

    assert summary["company"] == "Acme" and summary["mode"] == "full"
    assert (summary["tavily_credits"], summary["free_reads"], summary["tokens"]) == (11, 8, 150_000)
    assert summary["removed_claims"] == 2
    assert summary["bullets"] == 2  # facts only: not "not found" lines or analysis
    assert summary["backup_models"] == ["beam-1.0"]
    assert summary["errors"] == 1
    assert summary["accuracy"] == 4 and summary["completeness"] is None


def test_a_jobs_first_model_is_not_a_backup_even_if_another_job_backs_up_with_it():
    steps = [
        {"name": "9 fact_check", "model": "beam-1.0"},  # the fact-checker's main model
        {"name": "A2 answer", "model": "beam-1.0"},  # Ask's main model
        {"name": "6 analyst (people)", "model": "qwen3.8-flash"},
        {"name": "7 write_brief", "model": "qwen3.6-35b-a3b"},
        {"name": "11 expert_review", "model": "qwen3.6-35b-a3b"},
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


def test_the_dashboard_shows_each_jobs_models_and_how_many_briefs_had_errors():
    stats = MemoryRunStats()
    stats.add(run_summary(log(NOW, error="Timeout"), BRIEF))
    stats.add(run_summary(log(NOW - timedelta(hours=1)), BRIEF))

    data = dashboard_data(stats, NOW, credits_left=476, questions_week=0, credit_reserve=100)

    assert data["this_week"]["error_share"] == 0.5
    assert data["new_briefs_left"] == 34 and data["credit_reserve"] == 100
    checker = next(row for row in data["models"] if row["job"] == "Fact-checker")
    assert checker["main"] == "beam-1.0" and "beam-1.0" not in checker["backups"]


def test_the_mode_says_how_the_run_searched():
    update = run_summary(log(NOW, profile="skipped: updating the last brief"), BRIEF)
    saved = run_summary(log(NOW, plan="Acme news; reused 9 saved links for ['people']"), BRIEF)

    assert (update["mode"], saved["mode"]) == ("update", "saved links")


def test_the_dashboard_compares_this_week_with_last_and_counts_each_day():
    stats = MemoryRunStats()
    for days_ago, credits in ((0, 11), (0.01, 5), (2, 9), (9, 14)):
        summary = run_summary(log(NOW - timedelta(days=days_ago)), BRIEF)
        stats.add(summary | {"tavily_credits": credits})
    stats.add(run_summary(log(NOW), BRIEF) | {"tavily_credits": 11})  # the same run again

    data = dashboard_data(stats, NOW, credits_left=48, questions_week=3)

    assert data["credits_left"] == 48 and data["questions_week"] == 3
    assert data["this_week"]["briefs"] == 3 and data["this_week"]["credits"] == 8.3
    assert data["last_week"]["briefs"] == 1 and data["last_week"]["credits"] == 14
    assert len(data["per_day"]) == 14
    assert data["per_day"][-1] == {"day": "2026-10-30", "briefs": 2, "credits": 16}
    assert data["recent"][0]["started_at"] >= data["recent"][-1]["started_at"]


def test_the_dashboard_carries_the_limits_it_is_given():
    """The limits come from accounts/usage.py; with none given, it has an empty list."""
    stats = MemoryRunStats()
    row = {"name": "Research for everyone", "ok": False, "detail": "Paused."}

    assert dashboard_data(stats, NOW, 500, 0)["limits"] == []
    assert dashboard_data(stats, NOW, 50, 0, limits=[row])["limits"] == [row]
