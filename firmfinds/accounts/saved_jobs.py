"""Jobs saved from Find jobs, to come back to later (2026-10-31).

"Save job" on a job card keeps its title, employer, place, and the job's own page; the
Menu lists them, each opening that page, and any can be removed. Signed in, they're kept
with the account (the saved_jobs table, db/schema.sql); guests' stay in their browser
(app.js). One row per job page, so saving the same job twice keeps one.
"""

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlparse

from firmfinds.accounts.usage import PostgresStore

MAX_SAVED_JOBS = 100
MAX_TEXT = 200
MAX_URL = 2000


class BadJob(ValueError):
    """A saved job the page shouldn't have sent."""


def clean_job(title: str, company: str, location: str, url: str) -> dict:
    """The job as stored: a title and a web address are required; text is trimmed."""
    title, company, location, url = (part.strip() for part in (title, company, location, url))
    if not title:
        raise BadJob("A saved job needs its title.")
    address = urlparse(url)
    # Only https, like every other link the page shows (pentest, 2026-10-31).
    if address.scheme != "https" or not address.netloc or len(url) > MAX_URL:
        raise BadJob("A saved job needs the web address of its page.")
    return {
        "title": title[:MAX_TEXT],
        "company": company[:MAX_TEXT],
        "location": location[:MAX_TEXT],
        "url": url,
    }


class SavedJobStore(Protocol):
    def list(self, user_id: str) -> list[dict]: ...
    def save(self, user_id: str, job: dict) -> dict: ...
    def delete(self, user_id: str, job_id: int) -> bool: ...


@dataclass
class MemorySavedJobs:
    """Saved jobs in memory, gone when the server stops (local runs and tests)."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_id: int = 1

    def list(self, user_id: str) -> list[dict]:
        with self.lock:
            mine = [row for row in self.rows if row["user_id"] == user_id]
        return [shown(row) for row in sorted(mine, key=lambda row: row["saved_at"], reverse=True)]

    def save(self, user_id: str, job: dict) -> dict:
        with self.lock:
            self.rows = [
                row
                for row in self.rows
                if not (row["user_id"] == user_id and row["url"] == job["url"])
            ]
            row = job | {"id": self.next_id, "user_id": user_id, "saved_at": datetime.now(UTC)}
            self.next_id += 1
            self.rows.append(row)
            mine = sorted(
                (r for r in self.rows if r["user_id"] == user_id),
                key=lambda r: r["saved_at"],
                reverse=True,
            )
            dropped = {r["id"] for r in mine[MAX_SAVED_JOBS:]}
            self.rows = [r for r in self.rows if r["id"] not in dropped]
        return shown(row)

    def delete(self, user_id: str, job_id: int) -> bool:
        with self.lock:
            before = len(self.rows)
            self.rows = [
                row for row in self.rows if not (row["user_id"] == user_id and row["id"] == job_id)
            ]
            return len(self.rows) < before


def shown(row: dict) -> dict:
    """What the page gets: never the account's id."""
    return {
        "id": row["id"],
        "title": row["title"],
        "company": row["company"],
        "location": row["location"],
        "url": row["url"],
        "saved_at": row["saved_at"].isoformat(),
    }


class PostgresSavedJobs:
    """Saved jobs in the saved_jobs table. Every query names the account, so one person
    can never see or remove another's."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def list(self, user_id: str) -> list[dict]:
        rows = self.store.run(
            "SELECT id, title, company, location, url, saved_at FROM saved_jobs"
            " WHERE user_id = %s ORDER BY saved_at DESC",
            (user_id,),
        )
        return [shown(dict(zip(COLUMNS, row, strict=True))) for row in rows]

    def save(self, user_id: str, job: dict) -> dict:
        rows = self.store.run(
            "INSERT INTO saved_jobs (user_id, title, company, location, url)"
            " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (user_id, url) DO UPDATE SET"
            " title = excluded.title, company = excluded.company,"
            " location = excluded.location, saved_at = now()"
            " RETURNING id, title, company, location, url, saved_at",
            (user_id, job["title"], job["company"], job["location"], job["url"]),
        )
        self.store.run(
            "DELETE FROM saved_jobs WHERE user_id = %s AND id NOT IN"
            " (SELECT id FROM saved_jobs WHERE user_id = %s ORDER BY saved_at DESC LIMIT %s)",
            (user_id, user_id, MAX_SAVED_JOBS),
        )
        return shown(dict(zip(COLUMNS, rows[0], strict=True)))

    def delete(self, user_id: str, job_id: int) -> bool:
        rows = self.store.run(
            "DELETE FROM saved_jobs WHERE user_id = %s AND id = %s RETURNING id",
            (user_id, job_id),
        )
        return bool(rows)


COLUMNS = ("id", "title", "company", "location", "url", "saved_at")


def saved_jobs_for(usage_store: object) -> SavedJobStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresSavedJobs(usage_store)
    return MemorySavedJobs()
