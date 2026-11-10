"""Problem reports on a brief's lines: a wrong fact, an outdated one, another company.

2026-10-30: FirmFinds asks readers to trust its briefs, so a reader who spots a
mistake needs a quick way to say so. Readers who already trust a system flag problems
less, so reporting is one short form (the line, a reason, an optional note). Reports
show on the quality dashboard. They name the company and the line, never who sent them.
Stored in the brief_reports table (db/schema.sql) when DATABASE_URL is set, else memory.
"""

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from firmfinds.accounts.usage import PostgresStore
from firmfinds.core.text import has_control_characters

REASONS = {
    "wrong": "The fact is wrong",
    "outdated": "It's outdated",
    "other_company": "It's about another company",
    "source": "The source doesn't say this",
    "other": "Something else",
}
MAX_COMPANY = 100
MAX_LINE = 1000
MAX_NOTE = 500
# Everyone's reports together. A visitor's own limit (10 a minute) goes by a network
# address that can be faked, so without these a script could fill the free database, which
# turns read-only at 500 MB (security cycle, 2026-11-09). Real use is a few a week.
REPORTS_PER_HOUR_ALL = 30
REPORTS_PER_DAY_ALL = 100


class BadReport(ValueError):
    """A report the page shouldn't have sent: the message says what to fix."""


def clean_report(company: str, line: str, reason: str, note: str) -> dict:
    company, line, note = (" ".join(text.split()) for text in (company, line, note))
    if not company or len(company) > MAX_COMPANY:
        raise BadReport("Which brief is this about? Please reopen it and try again.")
    if not line or len(line) > MAX_LINE:
        raise BadReport("Please choose the line that has the problem.")
    if reason not in REASONS:
        raise BadReport("Please choose what's wrong.")
    if len(note) > MAX_NOTE:
        raise BadReport(f"Please keep the note under {MAX_NOTE} characters.")
    if any(has_control_characters(text) for text in (company, line, note)):
        raise BadReport("Please remove the unusual characters from the report.")
    return {"company": company, "line": line, "reason": reason, "note": note}


class ReportStore(Protocol):
    def add(self, report: dict) -> None: ...
    def since(self, start: datetime) -> list[dict]: ...
    def count_since(self, start: datetime) -> int: ...


_adding = threading.Lock()  # counting and saving together, so a burst can't all pass


def add_report(store: ReportStore, report: dict, now: datetime | None = None) -> bool:
    """Saves the report, unless everyone's reports together have reached the limit for
    the last hour or day: then False, and nothing is saved."""
    now = now or datetime.now(UTC)
    with _adding:
        if (
            store.count_since(now - timedelta(hours=1)) >= REPORTS_PER_HOUR_ALL
            or store.count_since(now - timedelta(days=1)) >= REPORTS_PER_DAY_ALL
        ):
            return False
        store.add(report)
        return True


@dataclass
class MemoryReports:
    rows: list[dict] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, report: dict) -> None:
        with self.lock:
            self.rows.append(report | {"created_at": datetime.now(UTC).isoformat()})

    def since(self, start: datetime) -> list[dict]:
        with self.lock:
            rows = [r for r in self.rows if datetime.fromisoformat(r["created_at"]) >= start]
        return sorted(rows, key=lambda r: r["created_at"], reverse=True)

    def count_since(self, start: datetime) -> int:
        return len(self.since(start))


class PostgresReports:
    def __init__(self, store: PostgresStore):
        self.store = store

    def add(self, report: dict) -> None:
        self.store.run(
            "INSERT INTO brief_reports (company, line, reason, note) VALUES (%s, %s, %s, %s)",
            (report["company"], report["line"], report["reason"], report["note"]),
        )

    def since(self, start: datetime) -> list[dict]:
        rows = self.store.run(
            "SELECT created_at, company, line, reason, note FROM brief_reports"
            " WHERE created_at >= %s ORDER BY created_at DESC",
            (start,),
        )
        return [
            {
                "created_at": r[0].isoformat(),
                "company": r[1],
                "line": r[2],
                "reason": r[3],
                "note": r[4],
            }
            for r in rows
        ]

    def count_since(self, start: datetime) -> int:
        return self.store.run(
            "SELECT count(*) FROM brief_reports WHERE created_at >= %s", (start,)
        )[0][0]


def reports_for(usage_store: object) -> ReportStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresReports(usage_store)
    return MemoryReports()
