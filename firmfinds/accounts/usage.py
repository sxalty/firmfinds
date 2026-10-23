"""How many briefs and company searches each person has left, kept in the database.

Rules (2026-10-22): researching a company and searching for companies are one use
each, from one pool. Signed-in accounts get 6 uses an hour and guests 3 (a guest is
recognized by network address, stored only as a salted hash). Each use comes back 60
minutes after it started. For everyone together: at most 15 uses an hour, and none when
Tavily has fewer than 100 free credits left this month (kept for development). Each number
can be changed in the environment without code.

Without DATABASE_URL (tests, or a laptop without Supabase), uses are kept in memory and
start over when the server restarts.
"""

import hashlib
import json
import os
import secrets
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, LiteralString, Protocol

from dotenv import load_dotenv

from firmfinds.accounts.limits import in_words, int_setting

UseKind = Literal["research", "discover"]
WINDOW = timedelta(hours=1)
TAVILY_USAGE_URL = "https://api.tavily.com/usage"


@dataclass(frozen=True)
class Person:
    """Who is asking: a signed-in account (user_id from Supabase) or a guest."""

    user_id: str | None = None
    email: str | None = None
    guest_hash: str | None = None

    @property
    def signed_in(self) -> bool:
        return self.user_id is not None


def guest(address: str, salt: str) -> Person:
    """A guest, known only by a salted hash of their network address, so the database never
    holds the address itself."""
    return Person(guest_hash=hashlib.sha256(f"{salt}:{address}".encode()).hexdigest())


class UsageStore(Protocol):
    def starts_since(self, person: Person, since: datetime) -> list[datetime]:
        """When this person's uses since `since` started, oldest first."""
        ...

    def count_since(self, since: datetime) -> int:
        """How many uses everyone together started since `since`."""
        ...

    def record_start(self, person: Person, kind: UseKind, at: datetime) -> int:
        """Save one use and return its id."""
        ...

    def record_credits(self, use_id: int, credits: float) -> None:
        """Save the search credits a finished use cost."""
        ...


@dataclass
class MemoryStore:
    """Uses kept in memory: for tests, and for running without a database."""

    rows: list[dict] = field(default_factory=list)

    def starts_since(self, person: Person, since: datetime) -> list[datetime]:
        return sorted(
            row["started_at"]
            for row in self.rows
            if row["person"] == person and row["started_at"] > since
        )

    def count_since(self, since: datetime) -> int:
        return sum(row["started_at"] > since for row in self.rows)

    def record_start(self, person: Person, kind: UseKind, at: datetime) -> int:
        self.rows.append({"person": person, "kind": kind, "started_at": at, "credits": None})
        return len(self.rows) - 1

    def record_credits(self, use_id: int, credits: float) -> None:
        self.rows[use_id]["credits"] = credits


class PostgresStore:
    """Uses in the usage_events table (db/schema.sql), with plain SQL."""

    def __init__(self, database_url: str):
        self.database_url = database_url

    def run(self, query: LiteralString, values: tuple) -> list[tuple]:
        import psycopg

        with psycopg.connect(self.database_url, autocommit=True, connect_timeout=10) as db:
            cursor = db.execute(query, values)
            return cursor.fetchall() if cursor.description else []

    def starts_since(self, person: Person, since: datetime) -> list[datetime]:
        if person.signed_in:
            query = (
                "SELECT started_at FROM usage_events"
                " WHERE user_id = %s AND started_at > %s ORDER BY started_at"
            )
        else:
            query = (
                "SELECT started_at FROM usage_events"
                " WHERE guest_hash = %s AND started_at > %s ORDER BY started_at"
            )
        who = person.user_id if person.signed_in else person.guest_hash
        return [started_at for (started_at,) in self.run(query, (who, since))]

    def count_since(self, since: datetime) -> int:
        return self.run("SELECT count(*) FROM usage_events WHERE started_at > %s", (since,))[0][0]

    def record_start(self, person: Person, kind: UseKind, at: datetime) -> int:
        rows = self.run(
            "INSERT INTO usage_events (user_id, guest_hash, kind, started_at)"
            " VALUES (%s, %s, %s, %s) RETURNING id",
            (person.user_id, person.guest_hash, kind, at),
        )
        return rows[0][0]

    def record_credits(self, use_id: int, credits: float) -> None:
        self.run("UPDATE usage_events SET tavily_credits = %s WHERE id = %s", (credits, use_id))


class TavilyCreditsLeft:
    """Free search credits left this month, from Tavily's own counter (free to ask), asked
    at most every 5 minutes. None when it can't be read: then this check doesn't block, and
    the per-person and hourly limits still apply."""

    def __init__(self, api_key: str | None, clock: Callable[[], float] = time.monotonic):
        self.api_key = api_key
        self.clock = clock
        self.checked_at: float | None = None
        self.left: int | None = None

    def __call__(self) -> int | None:
        if not self.api_key:
            return None
        if self.checked_at is None or self.clock() - self.checked_at > 300:
            self.left = self.ask_tavily()
            self.checked_at = self.clock()
        return self.left

    def ask_tavily(self) -> int | None:
        request = urllib.request.Request(
            TAVILY_USAGE_URL, headers={"Authorization": f"Bearer {self.api_key}"}
        )
        try:
            # Safe to open: a fixed https address (TAVILY_USAGE_URL), never user input.
            with urllib.request.urlopen(request, timeout=10) as response:  # nosec B310
                account = json.load(response)["account"]
            return int(account["plan_limit"] - account["plan_usage"])
        except Exception:
            return None


@dataclass(frozen=True)
class Allowance:
    """What the page shows: uses left this hour and when the next one comes back."""

    signed_in: bool
    email: str | None
    allowed: int
    used: int
    next_back_at: datetime | None  # when the oldest use this hour comes back
    signed_in_allowed: int  # shown to guests: "sign in for 6"

    @property
    def left(self) -> int:
        return max(0, self.allowed - self.used)

    def as_json(self) -> dict:
        return {
            "signed_in": self.signed_in,
            "email": self.email,
            "allowed": self.allowed,
            "left": self.left,
            "next_back_at": self.next_back_at.isoformat() if self.next_back_at else None,
            "signed_in_allowed": self.signed_in_allowed,
        }


class Usage:
    """Decides whether a brief or company search may start, and records it."""

    def __init__(
        self,
        store: UsageStore,
        credits_left: Callable[[], int | None],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        load_dotenv()
        self.store = store
        self.credits_left = credits_left
        self.clock = clock
        self.signed_in_allowed = int_setting("USES_PER_HOUR_SIGNED_IN", 6)
        self.guest_allowed = int_setting("USES_PER_HOUR_GUEST", 3)
        self.everyone_allowed = int_setting("USES_PER_HOUR_ALL", 15)
        self.credit_reserve = int_setting("CREDIT_RESERVE", 100)
        # One start at a time, so two quick clicks can't both take the last use.
        self.lock = threading.Lock()

    def allowance(self, person: Person) -> Allowance:
        now = self.clock()
        starts = self.store.starts_since(person, now - WINDOW)
        allowed = self.signed_in_allowed if person.signed_in else self.guest_allowed
        return Allowance(
            signed_in=person.signed_in,
            email=person.email,
            allowed=allowed,
            used=len(starts),
            next_back_at=starts[0] + WINDOW if starts else None,
            signed_in_allowed=self.signed_in_allowed,
        )

    def try_start(self, person: Person, kind: UseKind) -> str | Callable[[float], None]:
        """Record one use and return a function that saves its credits when it finishes, or
        return why it can't start now (and record nothing)."""
        with self.lock:
            if refusal := self.refusal(person):
                return refusal
            use_id = self.store.record_start(person, kind, self.clock())
        return lambda credits: self.store.record_credits(use_id, credits)

    def refusal(self, person: Person) -> str | None:
        now = self.clock()
        mine = self.allowance(person)
        if mine.left == 0 and mine.next_back_at:
            wait = in_words((mine.next_back_at - now).total_seconds())
            if person.signed_in:
                return (
                    f"You've used your {mine.allowed} uses for this hour. "
                    f"The next one comes back in {wait}."
                )
            return (
                f"Guests get {mine.allowed} uses an hour, and they're used up. Sign in for "
                f"{self.signed_in_allowed} an hour, or try again in {wait}."
            )
        if self.store.count_since(now - WINDOW) >= self.everyone_allowed:
            return (
                f"The app allows {self.everyone_allowed} uses an hour for everyone together, "
                "and they're used up. Please try again later this hour."
            )
        left = self.credits_left()
        if left is not None and left < self.credit_reserve:
            return (
                "The app has used this month's free search credits. It works again when "
                "they reset next month."
            )
        return None


def usage_from_env() -> Usage:
    """The database if DATABASE_URL is set, else memory; Tavily's counter if its key is set."""
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL", "").strip()
    store: UsageStore = PostgresStore(database_url) if database_url else MemoryStore()
    return Usage(store, TavilyCreditsLeft(os.environ.get("TAVILY_API_KEY")))


def guest_salt() -> str:
    """GUEST_SALT from the environment. Without one, a random salt for this run only, so
    guests' counts start over when the server restarts."""
    load_dotenv()
    return os.environ.get("GUEST_SALT", "").strip() or secrets.token_hex(16)
