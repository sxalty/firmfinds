"""Company briefs kept for an account, so a prep sheet for the same company soon after is
cut from the last one, or updates it, instead of researching it all again
(web/routes/prep.py, account_history).

Signed-in accounts' briefs are kept automatically (2026-10-28: "it is a SaaS not a top
secret build"), one per company (the latest) and at most MAX_SAVED per account; deleting
all prep sheets or the account deletes them too. Guests' aren't kept. Stored in the
saved_briefs table (db/schema.sql) when DATABASE_URL is set, else in memory for local runs
and tests. Until 2026-11-17 the old site listed them as "Your past briefs" and answered
questions from them (archive/old-tools branch).
"""

import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from firmfinds.accounts.usage import PostgresStore

MAX_SAVED = 50
MAX_BRIEF_BYTES = 1_000_000  # a Datadog brief with its sources is about 40 KB


class BriefStore(Protocol):
    def save(self, user_id: str, company: str, brief: dict) -> None: ...
    def latest(self, user_id: str, company: str) -> tuple[dict, datetime] | None: ...
    def delete_all(self, user_id: str) -> int: ...


def fits(brief: dict) -> bool:
    return len(json.dumps(brief)) <= MAX_BRIEF_BYTES


@dataclass
class MemoryBriefs:
    """Saved briefs in memory, gone when the server stops."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_id: int = 1

    def save(self, user_id: str, company: str, brief: dict) -> None:
        if not fits(brief):
            return
        with self.lock:
            self.rows = [
                r
                for r in self.rows
                if not (r["user_id"] == user_id and r["company"].lower() == company.lower())
            ]
            self.add(user_id, company, brief, datetime.now(UTC))

    def add(self, user_id: str, company: str, brief: dict, saved_at: datetime) -> None:
        """Adds a row and keeps the account's newest MAX_SAVED; the caller holds the lock."""
        self.rows.append(
            {
                "id": self.next_id,
                "user_id": user_id,
                "company": company,
                "brief": brief,
                "saved_at": saved_at,
            }
        )
        self.next_id += 1
        mine = sorted(
            (r for r in self.rows if r["user_id"] == user_id),
            key=lambda r: r["saved_at"],
            reverse=True,
        )
        extra = {r["id"] for r in mine[MAX_SAVED:]}
        self.rows = [r for r in self.rows if r["id"] not in extra]

    def latest(self, user_id: str, company: str) -> tuple[dict, datetime] | None:
        """The account's saved brief on this company and when it was saved."""
        with self.lock:
            return next(
                (
                    (r["brief"], r["saved_at"])
                    for r in self.rows
                    if r["user_id"] == user_id and r["company"].lower() == company.lower()
                ),
                None,
            )

    def delete_all(self, user_id: str) -> int:
        with self.lock:
            before = len(self.rows)
            self.rows = [r for r in self.rows if r["user_id"] != user_id]
            return before - len(self.rows)


class PostgresBriefs:
    """Saved briefs in the saved_briefs table, sharing the usage store's connections.
    Every query names the account and runs as the account (row-level security), so one
    person can never read another's briefs."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def save(self, user_id: str, company: str, brief: dict) -> None:
        if not fits(brief):
            return
        self.store.run_as(
            user_id,
            "INSERT INTO saved_briefs (user_id, company, brief) VALUES (%s, %s, %s)"
            " ON CONFLICT (user_id, lower(company))"
            " DO UPDATE SET company = excluded.company, brief = excluded.brief, saved_at = now()",
            (user_id, company, json.dumps(brief)),
        )
        self.keep_newest(user_id)

    def keep_newest(self, user_id: str) -> None:
        self.store.run_as(
            user_id,
            "DELETE FROM saved_briefs WHERE user_id = %s AND id NOT IN"
            " (SELECT id FROM saved_briefs WHERE user_id = %s ORDER BY saved_at DESC LIMIT %s)",
            (user_id, user_id, MAX_SAVED),
        )

    def latest(self, user_id: str, company: str) -> tuple[dict, datetime] | None:
        rows = self.store.run_as(
            user_id,
            "SELECT brief, saved_at FROM saved_briefs WHERE user_id = %s"
            " AND lower(company) = lower(%s)",
            (user_id, company),
        )
        return (rows[0][0], rows[0][1]) if rows else None

    def delete_all(self, user_id: str) -> int:
        rows = self.store.run_as(
            user_id, "DELETE FROM saved_briefs WHERE user_id = %s RETURNING id", (user_id,)
        )
        return len(rows)


def briefs_for(usage_store: object) -> BriefStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresBriefs(usage_store)
    return MemoryBriefs()
