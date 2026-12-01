"""Prep sheets (called prep packs in the code) saved to an account, so they open on any
device without a use (2026-11-16: "saved like past briefs"; no stages, notes or
deadlines; the star that pinned one to the top was removed on 2026-11-17).

One per job: its link without tracking parts, or the company and role for a pasted
posting. Making the same job's sheet again replaces it. The newest MAX_SAVED are kept,
newest first. Guests' sheets stay in their own browser (prep.js). Stored in the prep_packs
table (db/schema.sql) when DATABASE_URL is set, else in memory for local runs and tests.
"""

import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from firmfinds.accounts.usage import PostgresStore

MAX_SAVED = 50
MAX_PACK_BYTES = 1_000_000  # a pack with its sources is about 25 KB
MAX_KEY_CHARS = 500
# Link parts that say where a click came from, not which job it is.
TRACKING = ("utm_", "ref", "source", "src", "trk", "gclid", "fbclid", "lever-", "gh_src")


def job_key(link: str, company: str, role: str) -> str:
    """What makes two packs the same job: the link without tracking parts and its "#…",
    else the company and role read from a pasted posting."""
    if not link:
        return " ".join(f"{company}|{role}".lower().split()).replace(" |", "|").replace("| ", "|")
    address = urlsplit(link)
    kept = [
        (name, value)
        for name, value in parse_qsl(address.query, keep_blank_values=True)
        if not name.lower().startswith(TRACKING)
    ]
    path = address.path.rstrip("/")
    key = urlunsplit(("https", address.netloc.lower(), path, urlencode(kept), ""))
    return key[:MAX_KEY_CHARS]


@dataclass(frozen=True)
class SavedPack:
    id: int
    company: str
    role: str
    saved_at: datetime

    def as_json(self) -> dict:
        return {
            "id": self.id,
            "company": self.company,
            "role": self.role,
            "saved_at": self.saved_at.isoformat(),
        }


class PackStore(Protocol):
    def save(
        self, user_id: str, key: str, pack: dict, now: datetime | None = None
    ) -> int | None: ...
    def recent(self, user_id: str) -> list[SavedPack]: ...
    def texts(self, user_id: str) -> list[str]: ...
    def get(self, user_id: str, pack_id: int) -> dict | None: ...
    def delete(self, user_id: str, pack_id: int) -> bool: ...
    def delete_all(self, user_id: str) -> int: ...


def fits(pack: dict) -> bool:
    return len(json.dumps(pack)) <= MAX_PACK_BYTES


@dataclass
class MemoryPacks:
    """Saved packs in memory, gone when the server stops."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_id: int = 1

    def save(self, user_id: str, key: str, pack: dict, now: datetime | None = None) -> int | None:
        """The saved pack's id, or None when it is too large to be one."""
        if not fits(pack):
            return None
        now = now or datetime.now(UTC)
        with self.lock:
            row = next(
                (r for r in self.rows if r["user_id"] == user_id and r["job_key"] == key), None
            )
            if row is None:
                row = {"id": self.next_id, "user_id": user_id, "job_key": key}
                self.next_id += 1
                self.rows.append(row)
            row |= {
                "company": pack.get("company", ""),
                "role": pack.get("role", ""),
                "pack": pack,
                "saved_at": now,
            }
            mine = sorted(
                (r for r in self.rows if r["user_id"] == user_id),
                key=lambda r: r["saved_at"],
                reverse=True,
            )
            extra = {r["id"] for r in mine[MAX_SAVED:]}
            self.rows = [r for r in self.rows if r["id"] not in extra]
            return row["id"]

    def recent(self, user_id: str) -> list[SavedPack]:
        with self.lock:
            mine = [r for r in self.rows if r["user_id"] == user_id]
        mine.sort(key=lambda r: r["saved_at"], reverse=True)
        return [SavedPack(r["id"], r["company"], r["role"], r["saved_at"]) for r in mine]

    def texts(self, user_id: str) -> list[str]:
        """Every saved pack's text, newest first: Settings' Download all, in one request."""
        with self.lock:
            mine = [r for r in self.rows if r["user_id"] == user_id]
        mine.sort(key=lambda r: r["saved_at"], reverse=True)
        return [text for r in mine if (text := r["pack"].get("markdown"))]

    def mine(self, user_id: str, pack_id: int) -> dict | None:
        return next((r for r in self.rows if r["user_id"] == user_id and r["id"] == pack_id), None)

    def get(self, user_id: str, pack_id: int) -> dict | None:
        with self.lock:
            row = self.mine(user_id, pack_id)
            return row["pack"] if row else None

    def delete(self, user_id: str, pack_id: int) -> bool:
        with self.lock:
            row = self.mine(user_id, pack_id)
            if row:
                self.rows.remove(row)
            return row is not None

    def delete_all(self, user_id: str) -> int:
        with self.lock:
            before = len(self.rows)
            self.rows = [r for r in self.rows if r["user_id"] != user_id]
            return before - len(self.rows)


class PostgresPacks:
    """Saved packs in the prep_packs table, sharing the usage store's connections. Every
    query names the account and runs as the account (row-level security), so one person can
    never read or change another's packs."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def save(self, user_id: str, key: str, pack: dict, now: datetime | None = None) -> int | None:
        if not fits(pack):
            return None
        rows = self.store.run_as(
            user_id,
            "INSERT INTO prep_packs (user_id, job_key, company, role, pack, saved_at)"
            " VALUES (%s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (user_id, job_key) DO UPDATE SET company = excluded.company,"
            " role = excluded.role, pack = excluded.pack, saved_at = excluded.saved_at"
            " RETURNING id",
            (
                user_id,
                key,
                pack.get("company", ""),
                pack.get("role", ""),
                json.dumps(pack),
                now or datetime.now(UTC),
            ),
        )
        # The newest MAX_SAVED stay.
        self.store.run_as(
            user_id,
            "DELETE FROM prep_packs WHERE user_id = %s AND id NOT IN"
            " (SELECT id FROM prep_packs WHERE user_id = %s ORDER BY saved_at DESC LIMIT %s)",
            (user_id, user_id, MAX_SAVED),
        )
        return rows[0][0] if rows else None

    def recent(self, user_id: str) -> list[SavedPack]:
        rows = self.store.run_as(
            user_id,
            "SELECT id, company, role, saved_at FROM prep_packs WHERE user_id = %s"
            " ORDER BY saved_at DESC",
            (user_id,),
        )
        return [SavedPack(*row) for row in rows]

    def texts(self, user_id: str) -> list[str]:
        """Every saved pack's text, newest first. One query: Download all opened each pack
        with its own request and hit the 30-a-minute limit at 30 packs (audit, 2026-11-20)."""
        rows = self.store.run_as(
            user_id,
            "SELECT pack->>'markdown' FROM prep_packs WHERE user_id = %s ORDER BY saved_at DESC",
            (user_id,),
        )
        return [text for (text,) in rows if text]

    def get(self, user_id: str, pack_id: int) -> dict | None:
        rows = self.store.run_as(
            user_id,
            "SELECT pack FROM prep_packs WHERE user_id = %s AND id = %s",
            (user_id, pack_id),
        )
        return rows[0][0] if rows else None

    def delete(self, user_id: str, pack_id: int) -> bool:
        rows = self.store.run_as(
            user_id,
            "DELETE FROM prep_packs WHERE user_id = %s AND id = %s RETURNING id",
            (user_id, pack_id),
        )
        return bool(rows)

    def delete_all(self, user_id: str) -> int:
        rows = self.store.run_as(
            user_id, "DELETE FROM prep_packs WHERE user_id = %s RETURNING id", (user_id,)
        )
        return len(rows)


def packs_for(usage_store: object) -> PackStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresPacks(usage_store)
    return MemoryPacks()
