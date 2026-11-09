"""Past runs of Find companies and Find jobs, reopened free from the tool's side panel.

2026-11-09: "let Find companies and Find jobs save previous runs like Research
company". Signed in, the server keeps each search when it answers it, because a large job
search is more than the 64 KB a page may send back; guests' stay in their browser (app.js).
Searching for the same thing again keeps one, moved to the top. Each account keeps its
newest MAX_PER_TOOL of each tool. Stored in the past_searches table (db/schema.sql).
"""

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from psycopg.types.json import Jsonb

from firmfinds.accounts.usage import PostgresStore
from firmfinds.core.models import DiscoveryCriteria
from firmfinds.jobs.finder import JobCriteria

logger = logging.getLogger(__name__)

TOOLS = ("companies", "jobs")
MAX_PER_TOOL = 10
MAX_JOBS_KEPT = 50  # the first page or two of a search; keeps a big careers page's size down
MAX_RESULTS_CHARS = 300_000  # of a search's JSON; bigger ones aren't kept


def search_record(tool: str, label_parts: list[str], form: dict, results: dict) -> dict | None:
    """What's kept of one search, or None when its results are too big to keep."""
    if len(json.dumps(results)) > MAX_RESULTS_CHARS:
        return None
    key = hashlib.sha256(json.dumps(form, sort_keys=True).lower().encode()).hexdigest()
    label = " · ".join(part for part in label_parts if part)
    return {"tool": tool, "key": key, "label": label, "form": form, "results": results}


def company_search(criteria: DiscoveryCriteria, answer: dict) -> dict | None:
    """The record of a Find companies answer; a search that found none isn't kept."""
    if not answer["companies"]:
        return None
    form = {
        "industry": criteria.industry,
        "location": criteria.location,
        "size": criteria.size or "",
    }
    return search_record("companies", [criteria.industry, criteria.location], form, answer)


def job_search(criteria: JobCriteria, answer: dict) -> dict | None:
    """The record of a Find jobs answer; a search that found none isn't kept."""
    if not answer.get("jobs"):
        return None
    has_salary = criteria.salary_min is not None or criteria.salary_max is not None
    form = {
        "field": criteria.field,
        "company": criteria.company,
        "website": criteria.website,
        "country": criteria.country,
        "salary": (
            f"{criteria.salary_min or 0}-"
            f"{'' if criteria.salary_max is None else criteria.salary_max}"
            if has_salary
            else ""
        ),
        "level": criteria.level or "",
    }
    results = answer | {"jobs": answer["jobs"][:MAX_JOBS_KEPT]}
    parts = [criteria.field, criteria.company, criteria.country.upper(), criteria.level or ""]
    return search_record("jobs", parts, form, results)


def for_the_page(search: dict | None) -> dict | None:
    """What the page needs to keep a guest's search in the browser, beside the answer."""
    return search and {name: search[name] for name in ("key", "label", "form")}


class PastSearchStore(Protocol):
    def save(self, user_id: str, search: dict) -> None: ...

    def list(self, user_id: str, tool: str) -> list[dict]: ...

    def get(self, user_id: str, search_id: int) -> dict | None: ...

    def delete(self, user_id: str, search_id: int) -> bool: ...

    def delete_all(self, user_id: str, tool: str | None = None) -> None: ...


@dataclass
class MemorySearches:
    """Past searches in memory, gone when the server stops (tests)."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_id: int = 1

    def mine(self, user_id: str, tool: str) -> list[dict]:
        own = [r for r in self.rows if r["user_id"] == user_id and r["tool"] == tool]
        return sorted(own, key=lambda row: row["id"], reverse=True)

    def save(self, user_id: str, search: dict) -> None:
        with self.lock:
            tool = search["tool"]
            self.rows = [
                row
                for row in self.rows
                if not (
                    row["user_id"] == user_id
                    and row["tool"] == tool
                    and row["key"] == search["key"]
                )
            ]
            saved_at = datetime.now(UTC).isoformat()
            row = search | {"id": self.next_id, "user_id": user_id, "saved_at": saved_at}
            self.next_id += 1
            self.rows.append(row)
            dropped = {old["id"] for old in self.mine(user_id, tool)[MAX_PER_TOOL:]}
            self.rows = [old for old in self.rows if old["id"] not in dropped]

    def list(self, user_id: str, tool: str) -> list[dict]:
        with self.lock:
            return [
                {"id": row["id"], "label": row["label"], "saved_at": row["saved_at"]}
                for row in self.mine(user_id, tool)
            ]

    def get(self, user_id: str, search_id: int) -> dict | None:
        with self.lock:
            for row in self.rows:
                if row["user_id"] == user_id and row["id"] == search_id:
                    return {
                        name: row[name] for name in ("id", "label", "form", "results", "saved_at")
                    }
        return None

    def delete(self, user_id: str, search_id: int) -> bool:
        with self.lock:
            before = len(self.rows)
            self.rows = [
                row
                for row in self.rows
                if not (row["user_id"] == user_id and row["id"] == search_id)
            ]
            return len(self.rows) < before

    def delete_all(self, user_id: str, tool: str | None = None) -> None:
        with self.lock:
            self.rows = [
                row
                for row in self.rows
                if not (row["user_id"] == user_id and tool in (None, row["tool"]))
            ]


class PostgresSearches:
    """Past searches in the past_searches table. Every query names the account, so one
    person can never see or remove another's."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def save(self, user_id: str, search: dict) -> None:
        self.store.run(
            "INSERT INTO past_searches (user_id, tool, search_key, label, form, results)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (user_id, tool, search_key) DO UPDATE SET label = excluded.label,"
            " form = excluded.form, results = excluded.results, saved_at = now()",
            (
                user_id,
                search["tool"],
                search["key"],
                search["label"],
                Jsonb(search["form"]),
                Jsonb(search["results"]),
            ),
        )
        self.store.run(
            "DELETE FROM past_searches WHERE user_id = %s AND tool = %s AND id NOT IN"
            " (SELECT id FROM past_searches WHERE user_id = %s AND tool = %s"
            " ORDER BY saved_at DESC, id DESC LIMIT %s)",
            (user_id, search["tool"], user_id, search["tool"], MAX_PER_TOOL),
        )

    def list(self, user_id: str, tool: str) -> list[dict]:
        rows = self.store.run(
            "SELECT id, label, saved_at FROM past_searches WHERE user_id = %s AND tool = %s"
            " ORDER BY saved_at DESC, id DESC",
            (user_id, tool),
        )
        return [{"id": row[0], "label": row[1], "saved_at": row[2].isoformat()} for row in rows]

    def get(self, user_id: str, search_id: int) -> dict | None:
        rows = self.store.run(
            "SELECT id, label, form, results, saved_at FROM past_searches"
            " WHERE user_id = %s AND id = %s",
            (user_id, search_id),
        )
        if not rows:
            return None
        row = rows[0]
        return {
            "id": row[0],
            "label": row[1],
            "form": row[2],
            "results": row[3],
            "saved_at": row[4].isoformat(),
        }

    def delete(self, user_id: str, search_id: int) -> bool:
        return bool(
            self.store.run(
                "DELETE FROM past_searches WHERE user_id = %s AND id = %s RETURNING id",
                (user_id, search_id),
            )
        )

    def delete_all(self, user_id: str, tool: str | None = None) -> None:
        if tool is None:
            self.store.run("DELETE FROM past_searches WHERE user_id = %s", (user_id,))
        else:
            self.store.run(
                "DELETE FROM past_searches WHERE user_id = %s AND tool = %s", (user_id, tool)
            )


def past_searches_for(usage_store: object) -> PastSearchStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresSearches(usage_store)
    return MemorySearches()
