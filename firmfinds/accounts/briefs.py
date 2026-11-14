"""Briefs saved to an account, so they open on any device without using a brief.

Signed-in briefs are saved automatically (2026-10-28: "it is a SaaS not a top secret
build"), one per company (the latest) and at most MAX_SAVED per account; anyone can delete
one or all of theirs. Guests' briefs stay in their own browser (app.js). An opt-out switch
comes with the UI overhaul (PLAN.md). Stored in the saved_briefs table (db/schema.sql)
when DATABASE_URL is set, else in memory for local runs and tests.

Every account is also given the sample brief once, as an ordinary saved brief (on
2026-11-14): newer briefs push it down, and once deleted it stays gone, even after signing
in again, because the sample_brief_given table remembers who already had it.
"""

import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from firmfinds.accounts.usage import PostgresStore

MAX_SAVED = 50
MAX_BRIEF_BYTES = 1_000_000  # a Datadog brief with its sources is about 40 KB


@dataclass(frozen=True)
class SavedBrief:
    id: int
    company: str
    saved_at: datetime

    def as_json(self) -> dict:
        return {"id": self.id, "company": self.company, "saved_at": self.saved_at.isoformat()}


@dataclass(frozen=True)
class SavedBriefText:
    """One saved brief with its contents, for Ask your briefs (ask/answer.py)."""

    id: int
    company: str
    saved_at: datetime
    brief: dict


class BriefStore(Protocol):
    def save(self, user_id: str, company: str, brief: dict) -> None: ...
    def give_once(self, user_id: str, company: str, brief: dict, saved_at: datetime) -> None: ...
    def recent(self, user_id: str) -> list[SavedBrief]: ...
    def get(self, user_id: str, brief_id: int) -> dict | None: ...
    def latest(self, user_id: str, company: str) -> tuple[dict, datetime] | None: ...
    def everything(self, user_id: str) -> list[SavedBriefText]: ...
    def delete(self, user_id: str, brief_id: int) -> bool: ...
    def delete_all(self, user_id: str) -> int: ...


def fits(brief: dict) -> bool:
    return len(json.dumps(brief)) <= MAX_BRIEF_BYTES


@dataclass
class MemoryBriefs:
    """Saved briefs in memory, gone when the server stops."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_id: int = 1
    given: set[str] = field(default_factory=set)  # accounts that already had the sample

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

    def give_once(self, user_id: str, company: str, brief: dict, saved_at: datetime) -> None:
        """Saves `brief` the first time only, and never over the account's own brief on it."""
        with self.lock:
            if user_id in self.given:
                return
            self.given.add(user_id)
            if not any(
                r["user_id"] == user_id and r["company"].lower() == company.lower()
                for r in self.rows
            ):
                self.add(user_id, company, brief, saved_at)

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

    def recent(self, user_id: str) -> list[SavedBrief]:
        with self.lock:
            mine = [r for r in self.rows if r["user_id"] == user_id]
        mine.sort(key=lambda r: r["saved_at"], reverse=True)
        return [SavedBrief(r["id"], r["company"], r["saved_at"]) for r in mine]

    def get(self, user_id: str, brief_id: int) -> dict | None:
        with self.lock:
            return next(
                (r["brief"] for r in self.rows if r["id"] == brief_id and r["user_id"] == user_id),
                None,
            )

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

    def everything(self, user_id: str) -> list[SavedBriefText]:
        """All of the account's saved briefs with their contents, newest first."""
        with self.lock:
            mine = [r for r in self.rows if r["user_id"] == user_id]
        mine.sort(key=lambda r: r["saved_at"], reverse=True)
        return [SavedBriefText(r["id"], r["company"], r["saved_at"], r["brief"]) for r in mine]

    def delete(self, user_id: str, brief_id: int) -> bool:
        with self.lock:
            before = len(self.rows)
            self.rows = [
                r for r in self.rows if not (r["id"] == brief_id and r["user_id"] == user_id)
            ]
            return len(self.rows) < before

    def delete_all(self, user_id: str) -> int:
        with self.lock:
            before = len(self.rows)
            self.rows = [r for r in self.rows if r["user_id"] != user_id]
            return before - len(self.rows)


class PostgresBriefs:
    """Saved briefs in the saved_briefs table, sharing the usage store's connections.
    Every query names the account, so one person can never read another's briefs."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def save(self, user_id: str, company: str, brief: dict) -> None:
        if not fits(brief):
            return
        self.store.run(
            "INSERT INTO saved_briefs (user_id, company, brief) VALUES (%s, %s, %s)"
            " ON CONFLICT (user_id, lower(company))"
            " DO UPDATE SET company = excluded.company, brief = excluded.brief, saved_at = now()",
            (user_id, company, json.dumps(brief)),
        )
        self.keep_newest(user_id)

    def give_once(self, user_id: str, company: str, brief: dict, saved_at: datetime) -> None:
        """Saves `brief` the first time only, in one statement, so two requests at once
        can't both give it; never over the account's own brief on that company."""
        self.store.run(
            "WITH given AS (INSERT INTO sample_brief_given (user_id) VALUES (%s)"
            " ON CONFLICT (user_id) DO NOTHING RETURNING user_id)"
            " INSERT INTO saved_briefs (user_id, company, brief, saved_at)"
            " SELECT user_id, %s, %s, %s FROM given"
            " ON CONFLICT (user_id, lower(company)) DO NOTHING",
            (user_id, company, json.dumps(brief), saved_at),
        )
        self.keep_newest(user_id)

    def keep_newest(self, user_id: str) -> None:
        self.store.run(
            "DELETE FROM saved_briefs WHERE user_id = %s AND id NOT IN"
            " (SELECT id FROM saved_briefs WHERE user_id = %s ORDER BY saved_at DESC LIMIT %s)",
            (user_id, user_id, MAX_SAVED),
        )

    def recent(self, user_id: str) -> list[SavedBrief]:
        rows = self.store.run(
            "SELECT id, company, saved_at FROM saved_briefs WHERE user_id = %s"
            " ORDER BY saved_at DESC",
            (user_id,),
        )
        return [SavedBrief(row[0], row[1], row[2]) for row in rows]

    def get(self, user_id: str, brief_id: int) -> dict | None:
        rows = self.store.run(
            "SELECT brief FROM saved_briefs WHERE user_id = %s AND id = %s", (user_id, brief_id)
        )
        return rows[0][0] if rows else None

    def latest(self, user_id: str, company: str) -> tuple[dict, datetime] | None:
        rows = self.store.run(
            "SELECT brief, saved_at FROM saved_briefs WHERE user_id = %s"
            " AND lower(company) = lower(%s)",
            (user_id, company),
        )
        return (rows[0][0], rows[0][1]) if rows else None

    def everything(self, user_id: str) -> list[SavedBriefText]:
        """All of the account's saved briefs with their contents in one query (at most
        MAX_SAVED, about 40 KB each), newest first."""
        rows = self.store.run(
            "SELECT id, company, saved_at, brief FROM saved_briefs WHERE user_id = %s"
            " ORDER BY saved_at DESC",
            (user_id,),
        )
        return [SavedBriefText(row[0], row[1], row[2], row[3]) for row in rows]

    def delete(self, user_id: str, brief_id: int) -> bool:
        rows = self.store.run(
            "DELETE FROM saved_briefs WHERE user_id = %s AND id = %s RETURNING id",
            (user_id, brief_id),
        )
        return bool(rows)

    def delete_all(self, user_id: str) -> int:
        rows = self.store.run(
            "DELETE FROM saved_briefs WHERE user_id = %s RETURNING id", (user_id,)
        )
        return len(rows)


def briefs_for(usage_store: object) -> BriefStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresBriefs(usage_store)
    return MemoryBriefs()
