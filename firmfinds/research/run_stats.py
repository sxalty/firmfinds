"""A one-line summary of every research run, for the quality dashboard (2026-10-30).

Run logs are written to runs/, which Render wipes when the server sleeps, so the live
site's runs were lost. Each finished run now also saves a short summary in the run_stats
table (db/schema.sql): what it cost (Tavily credits, tokens, time), how much was read for
free, and how good it was (claims the fact check removed, bullets filled, backup models,
step errors, the hidden reviewer's scores). It names the company but never who ran it.
The same summary is built from a saved runs/ log, so old laptop runs can be loaded too.
"""

import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from firmfinds.accounts.usage import PostgresStore
from firmfinds.ai.lumen import BACKUP_MODELS
from firmfinds.research.render import SECTION_TITLES

# Sections whose bullets are facts (not analysis): how full a brief is.
FACT_SECTIONS = tuple(title for key, title in SECTION_TITLES.items() if key not in ("growth",))
REVIEW_SCORE = re.compile(r"\*\*(\w[\w ]*): (\d)/5\*\*")
DAYS_SHOWN = 14
RECENT_RUNS = 20


def bullets_filled(markdown: str) -> int:
    count, section = 0, None
    for line in markdown.splitlines():
        if line.startswith("## "):
            section = line[3:]
        elif section in FACT_SECTIONS and line.startswith("- ") and "not found" not in line:
            count += 1
    return count


def mode_of(steps: list[dict]) -> str:
    """How the run searched: in full, as an update of the account's last brief, or
    reusing everyone's saved links (research/shared_links.py)."""
    outputs = {step["name"]: step.get("output", "") for step in steps}
    if "skipped: updating" in outputs.get("1 fetch_profile", ""):
        return "update"
    if "reused" in outputs.get("2 plan_queries", ""):
        return "saved links"
    return "full"


def run_summary(log: dict, markdown: str, review: dict[str, int] | None = None) -> dict:
    """The summary of one run from its log (RunLog.as_dict, or a saved runs/ file)."""
    steps, totals = log.get("steps", []), log.get("totals", {})
    review = review or {}
    return {
        "started_at": started({"started_at": log["started"]}).isoformat(),
        "company": log.get("label", ""),
        "mode": mode_of(steps),
        "seconds": totals.get("seconds", 0),
        "tavily_credits": totals.get("tavily_credits", 0),
        "free_reads": sum(step.get("free_reads", 0) for step in steps),
        "tokens": totals.get("gemini_tokens", 0),
        "ai_calls": totals.get("gemini_calls", 0),
        "removed_claims": markdown.count("Removed by fact check"),
        "bullets": bullets_filled(markdown),
        "backup_models": sorted({s["model"] for s in steps if s.get("model") in BACKUP_MODELS}),
        "errors": sum(1 for step in steps if step.get("error")),
        "accuracy": review.get("accuracy"),
        "completeness": review.get("completeness"),
    }


def review_scores(review_markdown: str) -> dict[str, int]:
    """Scores from a saved review.md ("**accuracy: 4/5**")."""
    return {name: int(score) for name, score in REVIEW_SCORE.findall(review_markdown)}


class RunStatsStore(Protocol):
    def add(self, summary: dict) -> None: ...
    def since(self, start: datetime) -> list[dict]: ...


@dataclass
class MemoryRunStats:
    """Summaries in memory, gone when the server stops (local runs and tests)."""

    rows: list[dict] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, summary: dict) -> None:
        with self.lock:
            key = (summary["started_at"], summary["company"])
            if all((r["started_at"], r["company"]) != key for r in self.rows):
                self.rows.append(summary)

    def since(self, start: datetime) -> list[dict]:
        with self.lock:
            return sorted(
                (r for r in self.rows if started(r) >= start), key=lambda r: r["started_at"]
            )


class PostgresRunStats:
    """Summaries in the run_stats table; the same run is never added twice."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def add(self, summary: dict) -> None:
        self.store.run(
            "INSERT INTO run_stats (started_at, company, summary) VALUES (%s, %s, %s)"
            " ON CONFLICT (started_at, company) DO NOTHING",
            (started(summary), summary["company"], json.dumps(summary)),
        )

    def since(self, start: datetime) -> list[dict]:
        rows = self.store.run(
            "SELECT summary FROM run_stats WHERE started_at >= %s ORDER BY started_at",
            (start,),
        )
        return [row[0] for row in rows]


def run_stats_for(usage_store: object) -> RunStatsStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresRunStats(usage_store)
    return MemoryRunStats()


def started(summary: dict) -> datetime:
    """When the run started. Logs from before 2026-10-30 have no time zone: they were
    written in the machine's local time (a run at 10:19 showed as 5:19 taken as UTC)."""
    when = datetime.fromisoformat(summary["started_at"])
    return when if when.tzinfo else when.astimezone()


def average(rows: list[dict], key: str) -> float | None:
    values = [r[key] for r in rows if r.get(key) is not None]
    return round(sum(values) / len(values), 1) if values else None


def week_figures(rows: list[dict]) -> dict:
    return {
        "briefs": len(rows),
        "credits": average(rows, "tavily_credits"),
        "tokens": average(rows, "tokens"),
        "seconds": average(rows, "seconds"),
        "removed_claims": average(rows, "removed_claims"),
        "bullets": average(rows, "bullets"),
        "accuracy": average(rows, "accuracy"),
        "backup_share": round(sum(bool(r["backup_models"]) for r in rows) / len(rows), 2)
        if rows
        else None,
    }


def dashboard_data(
    store: RunStatsStore,
    now: datetime,
    credits_left: int | None,
    questions_week: int,
    reports: list[dict] | None = None,
) -> dict:
    """What /dashboard shows: credits left, credits per day, this week against last,
    the latest runs, and readers' problem reports (research/reports.py)."""
    reports = reports or []
    rows = store.since(now - timedelta(days=DAYS_SHOWN))
    today = now.date()
    days = [today - timedelta(days=n) for n in range(DAYS_SHOWN - 1, -1, -1)]
    per_day = {day: [r for r in rows if started(r).date() == day] for day in days}
    week_start = now - timedelta(days=7)
    return {
        "credits_left": credits_left,
        "per_day": [
            {
                "day": day.isoformat(),
                "briefs": len(runs),
                "credits": sum(r["tavily_credits"] for r in runs),
            }
            for day, runs in per_day.items()
        ],
        "this_week": week_figures([r for r in rows if started(r) >= week_start]),
        "last_week": week_figures([r for r in rows if started(r) < week_start]),
        "questions_week": questions_week,
        "recent": list(reversed(rows))[:RECENT_RUNS],
        "reports_week": sum(
            1 for r in reports if datetime.fromisoformat(r["created_at"]) >= week_start
        ),
        "reports": reports[:RECENT_RUNS],
        "today": today.isoformat(),
    }
