"""A one-line summary of every prep sheet, for the admin dashboard (2026-10-30; built
around prep sheets since 2026-11-18).

Run logs are written to runs/, which Render wipes when the server sleeps, so each sheet
also saves a short summary in the run_stats table (db/schema.sql, "kind": "sheet"): where
the posting was read, how the company's website was found, the fields it stated, talking
points and questions kept and dropped, values and interview steps found, and the whole
run's cost and time. A posting that couldn't be read saves its site ("kind": "refused").
They name the company but never who ran it. The dashboard is built from those: see
`dashboard_data`. Until 2026-11-20 each research run also saved a summary of its brief,
which the prep-sheet dashboard never read; older rows of it are skipped.
"""

import json
import statistics
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlparse

from firmfinds.accounts.usage import PostgresStore
from firmfinds.ai.lumen import job_of, model_lists

if TYPE_CHECKING:
    from firmfinds.prep.pack import Pack

PERIODS = (7, 14, 30)  # the dashboard's choices of days, 7 first
RECENT_RUNS = 20
EXPORTED_SHEETS = 500  # the most a period's CSV holds
# A sheet's job fields that a posting may leave out (company, role and link it always has).
SHEET_FIELDS = ("Team", "Skills", "Pay", "Location", "Deadline")
# How the company's website was found for a sheet: named in the posting's page, on the
# list of well-known companies' sites, by the AI lookup, by its paid search, or typed in.
WEBSITE_FOUND_BY = ("posting", "list", "lookup", "search", "typed")
# Where a sheet's company facts came from: new research, an update of the account's brief,
# or the account's brief from the last day, reused as it was.
BRIEF_KINDS = ("new", "update", "reused")
# A sheet for a company with no saved research or shared links: about 5 planned searches,
# 1 to 3 by the analysts, and 2 for the company's own pages (Airbnb and Stripe, 11 and 13
# on 2026-11-19, before the lean brief dropped three searches). Used when a period has no
# such sheet to measure: it decides how many new sheets the month's credits hold.
CREDITS_PER_NEW_SHEET = 11
MODEL_JOBS = {
    "fast": "Analysts, reading postings, website lookups, values and interview steps",
    "careful": "Writer, talking points, practice feedback",
    "check": "Fact-checker, talking-points check",
}


def backups_used(steps: list[dict]) -> list[str]:
    """Models that answered a step though they aren't first in its job's list. The same
    model can be one job's first choice and another's backup, as beam-1.0 is."""
    lists = model_lists()
    return sorted(
        {
            step["model"]
            for step in steps
            if step.get("model") and step["model"] != lists[job_of(step["name"])][0]
        }
    )


def site_of(link: str) -> str:
    """The site a posting's link is on ("boards.greenhouse.io"); "" for a pasted posting."""
    return (urlparse(link).hostname or "").removeprefix("www.") if link else ""


def sheet_summary(log: dict, pack: "Pack", found_by: str, brief: str) -> dict:
    """The summary of one prep sheet, from the whole run's log (research included) and the
    sheet itself. The role is the posting's title; who built it is never kept."""
    steps, totals = log.get("steps", []), log.get("totals", {})
    posting, talk = pack.posting, pack.talk
    stated = {
        "Team": posting.team,
        "Skills": posting.skills,
        "Pay": posting.pay_min or posting.pay_max,
        "Location": posting.location,
        "Deadline": posting.deadline,
    }
    sections = (
        pack.does,
        pack.money,
        pack.growth,
        pack.news,
        pack.people,
        talk.talking_points,
        talk.likely_questions,
        talk.recruiter_questions,
        talk.manager_questions,
    )
    return {
        "kind": "sheet",
        "started_at": started({"started_at": log["started"]}).isoformat(),
        "company": pack.company,
        "role": posting.role,
        "source": posting.read_from,
        "site": site_of(posting.link),
        "found_by": found_by if found_by in WEBSITE_FOUND_BY else "typed",
        "fields": [name for name in SHEET_FIELDS if stated[name]],
        "points": len(talk.talking_points),
        "questions": len(talk.recruiter_questions) + len(talk.manager_questions),
        "dropped": len(talk.dropped),
        "empty_sections": sum(not lines for lines in sections),
        "likely_questions": len(talk.likely_questions),
        # From the company's own pages (prep/company_pages.py); often not stated there.
        "values": len(pack.values),
        "interview_steps": len(pack.interview),
        "brief": brief if brief in BRIEF_KINDS else "new",
        "seconds": totals.get("seconds", 0),
        "tavily_credits": totals.get("tavily_credits", 0),
        "tokens": totals.get("ai_tokens", 0),
        "errors": sum(1 for step in steps if step.get("error")),
        "backup_models": backups_used(steps),
    }


def refused_summary(link: str, when: datetime, failed: bool = False) -> dict:
    """A posting that couldn't be read: its site, so the dashboard shows which sites refuse
    (LinkedIn asks robots to stay away); `failed` when it was our side, not the site."""
    site = site_of(link) or "pasted text"
    return {
        "kind": "refused",
        "started_at": when.isoformat(),
        "company": site,
        "site": site,
        "reason": "failed" if failed else "unreadable",
    }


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


def share(rows: list[dict], test) -> float | None:
    """The part of `rows` that pass `test`, from 0 to 1; None with no rows."""
    return round(sum(1 for r in rows if test(r)) / len(rows), 2) if rows else None


def slowest(seconds: list[float]) -> float | None:
    """The time 9 sheets in 10 beat; the slowest one when there are fewer than 10."""
    if len(seconds) < 10:
        return max(seconds, default=None)
    return round(statistics.quantiles(seconds, n=10)[-1], 1)


def models_in_use() -> list[dict]:
    """Each job's main model and backups, as this server is really set up."""
    lists = model_lists()
    return [
        {"job": title, "main": lists[job][0], "backups": list(lists[job][1:])}
        for job, title in MODEL_JOBS.items()
    ]


def signals(sheets: list[dict], refused: list[dict]) -> dict:
    """The four numbers at the top, for one period: Google's "golden signals" for watching
    a service (traffic, errors, latency, saturation), with saturation added by the caller."""
    seconds = [r["seconds"] for r in sheets if r.get("seconds")]
    with_errors = sum(1 for r in sheets if r.get("errors"))
    return {
        "sheets": len(sheets),
        "failures": with_errors + len(refused),
        "sheets_with_errors": with_errors,
        "refused": len(refused),
        "median_seconds": round(statistics.median(seconds), 1) if seconds else None,
        "slowest_seconds": slowest(seconds),
        "credits": round(sum(r.get("tavily_credits", 0) for r in sheets), 1),
    }


def dashboard_data(
    store: RunStatsStore,
    now: datetime,
    credits_left: int | None,
    credit_reserve: int = 0,
    limits: list[dict] | None = None,
    days: int = PERIODS[0],
) -> dict:
    """What the dashboard shows for the last `days` (7, 14 or 30), each figure beside the
    same figure for the `days` before, from research on dashboards (Few: the most important
    numbers on one screen; Shneiderman: overview first, then details on demand; Janes et
    al.: each figure says the question it answers, which the page's labels do):
    - the top row: sheets, failures (sheets with a failed step, and postings that couldn't
      be read), time to a sheet, and credits left with how many new sheets they hold;
    - where postings came from and which sites refused; how each website was found;
    - sheet quality: fields stated, talking points and questions kept and dropped, sheets
      with an empty section, with the company's values and with its interview steps;
    - cost by where the company facts came from, and sheets and credits per day;
    - the limits and models in use, and the latest sheets with every detail (all of the
      period's sheets too, for the page's Download CSV)."""
    days = days if days in PERIODS else PERIODS[0]
    rows = store.since(now - timedelta(days=2 * days))
    cutoff = now - timedelta(days=days)
    now_rows = [r for r in rows if started(r) >= cutoff]
    before_rows = [r for r in rows if started(r) < cutoff]

    def kind(rows: list[dict], name: str) -> list[dict]:
        return [r for r in rows if r.get("kind") == name]

    sheets, before = kind(now_rows, "sheet"), kind(before_rows, "sheet")
    refused, refused_before = kind(now_rows, "refused"), kind(before_rows, "refused")
    today = now.date()
    day_list = [today - timedelta(days=n) for n in range(days - 1, -1, -1)]
    new_research = [r for r in sheets if r.get("brief") == "new"]
    per_sheet = average(new_research, "tavily_credits") or CREDITS_PER_NEW_SHEET
    found = Counter(r.get("found_by") for r in sheets)
    looked = [r for r in sheets if "values" in r]  # sheets that read the company's pages
    return {
        "days": days,
        "periods": list(PERIODS),
        "today": today.isoformat(),
        "now": signals(sheets, refused),
        "before": signals(before, refused_before),
        "credits_left": credits_left,
        "credit_reserve": credit_reserve,
        "credits_per_sheet": per_sheet,
        "sheets_left": None
        if credits_left is None
        else int(max(0, credits_left - credit_reserve) // max(per_sheet, 1)),
        "per_day": [
            {
                "day": day.isoformat(),
                "sheets": sum(1 for r in sheets if started(r).date() == day),
                "credits": round(
                    sum(r.get("tavily_credits", 0) for r in sheets if started(r).date() == day), 1
                ),
            }
            for day in day_list
        ],
        "sources": [
            {"name": name, "sheets": count}
            for name, count in Counter(r.get("source", "") for r in sheets).most_common()
        ],
        "refused_sites": [
            {"site": site, "count": count}
            for site, count in Counter(r.get("site", "") for r in refused).most_common()
        ],
        "found_by": [{"how": how, "sheets": found.get(how, 0)} for how in WEBSITE_FOUND_BY],
        "quality": {
            "fields": [
                {"field": name, "share": share(sheets, lambda r, n=name: n in r.get("fields", []))}
                for name in SHEET_FIELDS
            ],
            "points": average(sheets, "points"),
            "questions": average(sheets, "questions"),
            "dropped": average(sheets, "dropped"),
            "empty_share": share(sheets, lambda r: r.get("empty_sections", 0) > 0),
            # Only sheets that looked: those from before 2026-11-19 didn't, and counting
            # them as none would read low for weeks.
            "values_share": share(looked, lambda r: bool(r.get("values"))),
            "interview_share": share(looked, lambda r: bool(r.get("interview_steps"))),
            "backup_share": share(sheets, lambda r: bool(r.get("backup_models"))),
        },
        "cost": [
            {
                "brief": brief,
                "sheets": len(group),
                "credits": average(group, "tavily_credits"),
                "seconds": average(group, "seconds"),
            }
            for brief in BRIEF_KINDS
            if (group := [r for r in sheets if r.get("brief") == brief])
        ],
        "limits": limits or [],
        "models": models_in_use(),
        "recent": list(reversed(sheets))[:RECENT_RUNS],
        "sheets": list(reversed(sheets))[:EXPORTED_SHEETS],  # for Download CSV
    }
