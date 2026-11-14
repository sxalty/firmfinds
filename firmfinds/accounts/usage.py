"""What each person may start, kept in the database so restarts don't reset it.

Rules (2026-10-22; tightened 2026-10-23 after an abuse review):
- A brief or a company search is one use, from one pool: 6 an hour for an account and 3
  for a guest; each comes back 60 minutes after it started.
- All guests together share 6 an hour. A guest is known only by their network address,
  which a visitor can fake, so per-guest limits are only for fairness; the shared guest
  pool is what holds (X-Forwarded-For spoofing CVEs 2025-2026; Kelly et al. 2021,
  "Denial of Wallet").
- Everyone together: at most 20 an hour and 40 a day, and nothing starts when Tavily has
  fewer than 100 free credits left this month (OWASP LLM10:2025, unbounded consumption).
- Website lookups (one small AI call) and their paid fallback search are counted the same
  way, with their own, smaller pools.
- Job searches (2026-10-25) spend no Tavily credits or AI calls, only the free job
  sources' shared allowance (jobs/sources.py), so they have their own, generous pool.
- Guests can't take the day or the month from accounts (security cycle, 2026-11-09: one
  guest script could use all 40 of a day's uses in 13 hours and the month's credits in 35).
  All guests together get half of each pool's uses a day, and they can't use the credits
  kept for accounts: 10 for each day left in the month, today included, on top of the
  reserve, with room for the brief being started. Each midnight (UTC, like Tavily's
  month) releases a day's credits to them.

Checking and recording happen under one lock, so simultaneous requests can't all pass the
same check (Kettle 2023, race conditions). Without DATABASE_URL (tests, or a laptop
without Supabase), uses are kept in memory and start over when the server restarts.
"""

import calendar
import hashlib
import ipaddress
import json
import math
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
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from firmfinds.accounts.limits import in_words, int_setting
from firmfinds.core.budget import Budget

UseKind = Literal["research", "discover", "lookup", "lookup_search", "jobs", "ask"]
WINDOW = timedelta(hours=1)
DAY = timedelta(days=1)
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

    @property
    def key(self) -> str:
        """One string per person, for telling people apart while their runs are going."""
        return f"user:{self.user_id}" if self.signed_in else f"guest:{self.guest_hash}"


def guest(address: str, salt: str) -> Person:
    """A guest, known only by a salted hash of their network address, so the database never
    holds the address itself. IPv6 addresses count by their /64 network: one home or phone
    gets a whole /64, so rotating within it would otherwise give fresh guests."""
    address = address.strip()
    try:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            address = str(ip.ipv4_mapped)  # "::ffff:1.2.3.4" is the IPv4 address 1.2.3.4
        elif isinstance(ip, ipaddress.IPv6Address):
            address = str(ipaddress.ip_network(f"{ip}/64", strict=False))
        else:
            address = str(ip)
    except ValueError:
        pass  # not an IP address (e.g. "unknown"); hashed as given
    return Person(guest_hash=hashlib.sha256(f"{salt}:{address}".encode()).hexdigest())


@dataclass(frozen=True)
class Pool:
    """Kinds of use that share limits, per rolling hour unless named otherwise."""

    name: str  # in messages: "You've used your 6 uses for this hour."
    kinds: tuple[UseKind, ...]
    per_account: int
    per_guest: int
    all_guests: int
    everyone: int
    all_guests_per_day: int  # of everyone_per_day; the rest is only for accounts
    everyone_per_day: int
    spends_credits: bool  # stops at the Tavily credit reserve


def pools_from_env() -> dict[str, Pool]:
    """The limits; the main ones can be changed in the environment without code."""
    return {
        "uses": Pool(
            "uses",
            ("research", "discover"),
            per_account=int_setting("USES_PER_HOUR_SIGNED_IN", 6),
            per_guest=int_setting("USES_PER_HOUR_GUEST", 3),
            all_guests=int_setting("USES_PER_HOUR_ALL_GUESTS", 6),
            everyone=int_setting("USES_PER_HOUR_ALL", 20),
            all_guests_per_day=int_setting("USES_PER_DAY_ALL_GUESTS", 20),
            everyone_per_day=int_setting("USES_PER_DAY_ALL", 40),
            spends_credits=True,
        ),
        "lookups": Pool(
            "website lookups",
            ("lookup",),
            per_account=int_setting("LOOKUPS_PER_HOUR_SIGNED_IN", 20),
            per_guest=int_setting("LOOKUPS_PER_HOUR_GUEST", 10),
            all_guests=int_setting("LOOKUPS_PER_HOUR_ALL_GUESTS", 30),
            everyone=int_setting("LOOKUPS_PER_HOUR_ALL", 60),
            all_guests_per_day=int_setting("LOOKUPS_PER_DAY_ALL_GUESTS", 150),
            everyone_per_day=int_setting("LOOKUPS_PER_DAY_ALL", 300),
            spends_credits=False,
        ),
        "lookup searches": Pool(
            "website searches",
            ("lookup_search",),
            per_account=int_setting("LOOKUP_SEARCHES_PER_HOUR_SIGNED_IN", 3),
            per_guest=int_setting("LOOKUP_SEARCHES_PER_HOUR_GUEST", 2),
            all_guests=int_setting("LOOKUP_SEARCHES_PER_HOUR_ALL_GUESTS", 5),
            everyone=int_setting("LOOKUP_SEARCHES_PER_HOUR_ALL", 10),
            all_guests_per_day=int_setting("LOOKUP_SEARCHES_PER_DAY_ALL_GUESTS", 20),
            everyone_per_day=int_setting("LOOKUP_SEARCHES_PER_DAY_ALL", 40),
            spends_credits=True,
        ),
        "jobs": Pool(
            "job searches",
            ("jobs",),
            per_account=int_setting("JOB_SEARCHES_PER_HOUR_SIGNED_IN", 20),
            per_guest=int_setting("JOB_SEARCHES_PER_HOUR_GUEST", 10),
            all_guests=int_setting("JOB_SEARCHES_PER_HOUR_ALL_GUESTS", 30),
            everyone=int_setting("JOB_SEARCHES_PER_HOUR_ALL", 60),
            all_guests_per_day=int_setting("JOB_SEARCHES_PER_DAY_ALL_GUESTS", 100),
            everyone_per_day=int_setting("JOB_SEARCHES_PER_DAY_ALL", 200),
            spends_credits=False,
        ),
        # Ask your briefs: signed-in only (2026-10-29), 3 AI calls and no credits.
        "questions": Pool(
            "questions",
            ("ask",),
            per_account=int_setting("QUESTIONS_PER_HOUR_SIGNED_IN", 20),
            per_guest=0,
            all_guests=0,
            everyone=int_setting("QUESTIONS_PER_HOUR_ALL", 100),
            all_guests_per_day=0,
            everyone_per_day=int_setting("QUESTIONS_PER_DAY_ALL", 400),
            spends_credits=False,
        ),
    }


class UsageStore(Protocol):
    def starts_since(
        self, person: Person, since: datetime, kinds: tuple[UseKind, ...]
    ) -> list[datetime]:
        """When this person's uses of these kinds since `since` started, oldest first."""
        ...

    def count_since(
        self, since: datetime, kinds: tuple[UseKind, ...], guests_only: bool = False
    ) -> int:
        """How many uses of these kinds everyone (or all guests) started since `since`."""
        ...

    def record_start(self, person: Person, kind: UseKind, at: datetime) -> None:
        """Save one use."""
        ...


@dataclass
class MemoryStore:
    """Uses kept in memory: for tests, and for running without a database."""

    rows: list[dict] = field(default_factory=list)

    def starts_since(
        self, person: Person, since: datetime, kinds: tuple[UseKind, ...]
    ) -> list[datetime]:
        return sorted(
            row["started_at"]
            for row in self.rows
            if row["person"] == person and row["started_at"] > since and row["kind"] in kinds
        )

    def count_since(
        self, since: datetime, kinds: tuple[UseKind, ...], guests_only: bool = False
    ) -> int:
        return sum(
            row["started_at"] > since
            and row["kind"] in kinds
            and not (guests_only and row["person"].signed_in)
            for row in self.rows
        )

    def record_start(self, person: Person, kind: UseKind, at: datetime) -> None:
        self.rows.append({"person": person, "kind": kind, "started_at": at})


# At most this many open database connections, shared by every request. Opening one per
# request let a flood of cheap requests use up Supabase's connections, and then nothing
# could start (abuse review, 2026-10-23; OWASP API4:2023).
MAX_DATABASE_CONNECTIONS = 4


THIS_COMPUTER = ("localhost", "127.0.0.1", "::1")


def encrypted(database_url: str) -> str:
    """The database's address, asking for an encrypted connection unless it states its own
    mode. Postgres's default only prefers encryption, so someone between the server and
    the database could make the connection fall back to plain text (security cycle,
    2026-11-09). A database on this computer (the tests' temporary one) is left alone:
    there is no network in between."""
    settings = conninfo_to_dict(database_url)
    host = str(settings.get("host") or "")
    if "sslmode" in settings or not host or host.startswith("/") or host in THIS_COMPUTER:
        return database_url
    return make_conninfo(database_url, sslmode="require")


class PostgresStore:
    """Uses in the usage_events table (db/schema.sql), with plain SQL."""

    def __init__(self, database_url: str):
        self.database_url = database_url
        self._pool = None
        self._pool_lock = threading.Lock()

    def pool(self):
        """The shared connections, opened on first use (so tests and startup need none)."""
        with self._pool_lock:
            if self._pool is None:
                from psycopg_pool import ConnectionPool

                self._pool = ConnectionPool(
                    encrypted(self.database_url),
                    min_size=0,
                    max_size=MAX_DATABASE_CONNECTIONS,
                    timeout=10,  # waiting longer for a free connection fails plainly
                    # Tested before each use, replacing one the database has dropped.
                    # Regression (sweep, 2026-11-06): after a drop, the next 4 requests each
                    # failed on a dead connection, and a brief could fail to save.
                    check=ConnectionPool.check_connection,
                    kwargs={"autocommit": True, "connect_timeout": 10},
                    open=True,
                )
            return self._pool

    def run(self, query: LiteralString | sql.Composed, values: tuple) -> list[tuple]:
        """Only SQL written in the code, or composed from it with psycopg's sql module
        (names quoted as identifiers): never text pasted into a query."""
        with self.pool().connection() as db:
            cursor = db.execute(query, values)
            return cursor.fetchall() if cursor.description else []

    def starts_since(
        self, person: Person, since: datetime, kinds: tuple[UseKind, ...]
    ) -> list[datetime]:
        if person.signed_in:
            query = (
                "SELECT started_at FROM usage_events WHERE user_id = %s"
                " AND started_at > %s AND kind = ANY(%s) ORDER BY started_at"
            )
        else:
            query = (
                "SELECT started_at FROM usage_events WHERE guest_hash = %s"
                " AND started_at > %s AND kind = ANY(%s) ORDER BY started_at"
            )
        who = person.user_id if person.signed_in else person.guest_hash
        return [started_at for (started_at,) in self.run(query, (who, since, list(kinds)))]

    def count_since(
        self, since: datetime, kinds: tuple[UseKind, ...], guests_only: bool = False
    ) -> int:
        if guests_only:
            query = (
                "SELECT count(*) FROM usage_events WHERE started_at > %s"
                " AND kind = ANY(%s) AND guest_hash IS NOT NULL"
            )
        else:
            query = "SELECT count(*) FROM usage_events WHERE started_at > %s AND kind = ANY(%s)"
        return self.run(query, (since, list(kinds)))[0][0]

    def record_start(self, person: Person, kind: UseKind, at: datetime) -> None:
        self.run(
            "INSERT INTO usage_events (user_id, guest_hash, kind, started_at)"
            " VALUES (%s, %s, %s, %s)",
            (person.user_id, person.guest_hash, kind, at),
        )


class TavilyCreditsLeft:
    """Free search credits left this month, from Tavily's own counter (free to ask), asked
    at most every 5 minutes. A read that fails keeps the last count and is tried again
    after a minute (Tavily refuses reads that come too often): making the count unknown
    switched the credit limits off for the whole 5 minutes (seen 2026-11-12). None only
    while no read has worked yet: then this check doesn't block, and the per-person and
    hourly limits still apply."""

    def __init__(self, api_key: str | None, clock: Callable[[], float] = time.monotonic):
        self.api_key = api_key
        self.clock = clock
        self.ask_again_at: float | None = None
        self.left: int | None = None

    def __call__(self) -> int | None:
        if not self.api_key:
            return None
        if self.ask_again_at is None or self.clock() > self.ask_again_at:
            answer = self.ask_tavily()
            if answer is not None:
                self.left = answer
            self.ask_again_at = self.clock() + (300 if answer is not None else 60)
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


SEARCHING_PAUSED = (
    "New research is paused: FirmFinds has used this month's free web searches. It works "
    "again when the monthly allowance resets."
)
COUNTER_UNREADABLE = (
    "Tavily's credit counter can't be read right now, so the credit limits aren't applied. "
    "The hourly and daily limits still are."
)


def limit(name: str, ok: bool, detail: str) -> dict:
    """One row of the dashboard's "Limits right now"."""
    return {"name": name, "ok": ok, "detail": detail}


GUESTS_PAUSED = (
    "New research is paused for guests: the free web searches left right now are kept for "
    "signed-in accounts. Sign in to carry on, or try again in {wait}."
)


@dataclass(frozen=True)
class Allowance:
    """What the page shows: uses left this hour and when the next one comes back."""

    signed_in: bool
    email: str | None
    allowed: int
    used: int
    next_back_at: datetime | None  # when the oldest use this hour comes back
    signed_in_allowed: int  # shown to guests: "sign in for 6"
    # The month's search credits are down to the reserve: research and company searches
    # wait for the reset, so the page says so before anyone tries (2026-10-30).
    searching_paused: bool = False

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
            "searching_paused": self.searching_paused,
        }


class Usage:
    """Decides whether a brief, company search, website lookup, or job search may start, and
    records it."""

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
        self.pools = pools_from_env()
        self.credit_reserve = int_setting("CREDIT_RESERVE", 100)
        self.credits_kept_per_day = int_setting("CREDITS_KEPT_PER_DAY", 10)
        # Checking and recording together, so simultaneous requests can't all pass.
        self.lock = threading.Lock()

    @property
    def signed_in_allowed(self) -> int:
        return self.pools["uses"].per_account

    def pool_for(self, kind: UseKind) -> Pool:
        return next(pool for pool in self.pools.values() if kind in pool.kinds)

    def allowance(self, person: Person) -> Allowance:
        """Briefs and company searches left for this person this hour."""
        pool = self.pools["uses"]
        now = self.clock()
        starts = self.store.starts_since(person, now - WINDOW, pool.kinds)
        return Allowance(
            signed_in=person.signed_in,
            email=person.email,
            allowed=pool.per_account if person.signed_in else pool.per_guest,
            used=len(starts),
            next_back_at=starts[0] + WINDOW if starts else None,
            signed_in_allowed=pool.per_account,
            searching_paused=self.searching_paused(),
        )

    def searching_paused(self) -> bool:
        """Whether Tavily's free credits this month are down to the reserve. Unknown (its
        counter can't be read) counts as not paused, as in the check before each search."""
        left = self.credits_left()
        return left is not None and left < self.credit_reserve

    def guests_line(self, now: datetime) -> tuple[int, int]:
        """The credits guests may not go below today, and the days left in the month, today
        included. Credits are kept from guests for each of those days, on top of the
        reserve, so accounts can research every day whatever guests do; each midnight
        releases a day's worth. A run's cost is known only when it ends, so a guest's
        starts only with a whole brief's credits to spare above what is kept."""
        days_left = calendar.monthrange(now.year, now.month)[1] - now.day + 1
        kept = self.credit_reserve + self.credits_kept_per_day * days_left + Budget().max_credits
        return kept, days_left

    def guests_wait(self, now: datetime) -> float | None:
        """Seconds until guests may next spend search credits, or None if they may now."""
        left = self.credits_left()
        kept, days_left = self.guests_line(now)
        if left is None or left >= kept:
            return None
        # Never past the 1st of next month: Tavily's credits start over then.
        midnights = min(math.ceil((kept - left) / self.credits_kept_per_day), days_left)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return (today + timedelta(days=midnights) - now).total_seconds()

    def limits(self) -> list[dict]:
        """Each limit that can stop people for more than an hour, for the admin dashboard:
        its name, whether it's fine ("ok": a green tick) or stopping people now (a red
        cross), and a line with the numbers. Nothing told the owner when a limit began refusing
        people (security cycle 1), and the owner chose this over an outside alert service; ticks
        and crosses, the owner 2026-11-14. Hourly limits aren't listed: they clear by themselves
        within the hour. With Tavily's counter unreadable, the credit limits can't be
        applied, so they're crossed too."""
        now = self.clock()
        left = self.credits_left()
        unread = "Not applied: Tavily's credit counter can't be read."
        if left is None:
            counter = limit("Tavily's credit counter", False, COUNTER_UNREADABLE)
            everyone = limit("Research for everyone", False, unread)
            guests = limit("Guests' share of credits", False, unread)
        else:
            counter = limit("Tavily's credit counter", True, f"{left} search credits left.")
            reserve = self.credit_reserve
            if left < reserve:
                everyone = limit(
                    "Research for everyone",
                    False,
                    f"Paused: {left} credits left, under the reserve of {reserve}. It resumes "
                    "when the credits start over on the 1st.",
                )
            else:
                everyone = limit(
                    "Research for everyone", True, f"Open: above the reserve of {reserve}."
                )
            line = self.guests_line(now)[0]
            if (wait := self.guests_wait(now)) is not None:
                guests = limit(
                    "Guests' share of credits",
                    False,
                    f"Paused: today guests stop below {line}. Accounts can still research. "
                    f"Guests can start again in {in_words(wait)}.",
                )
            else:
                guests = limit(
                    "Guests' share of credits", True, f"Open: today guests stop below {line}."
                )
        pool = self.pools["uses"]
        back = "Each use comes back a day after it started."
        used = self.store.count_since(now - DAY, pool.kinds)
        cap = pool.everyone_per_day
        everyones_uses = (
            limit("Everyone's uses today", True, f"{used} of {cap} used.")
            if used < cap
            else limit(
                "Everyone's uses today",
                False,
                f"All {cap} used, so new briefs and company searches are refused. {back}",
            )
        )
        used = self.store.count_since(now - DAY, pool.kinds, guests_only=True)
        cap = pool.all_guests_per_day
        guests_uses = (
            limit("Guests' uses today", True, f"{used} of {cap} used.")
            if used < cap
            else limit(
                "Guests' uses today",
                False,
                f"All {cap} used, so guests are refused. {back} Accounts can still research.",
            )
        )
        return [counter, everyone, guests, everyones_uses, guests_uses]

    def try_start(self, person: Person, kind: UseKind) -> str | None:
        """Record one use, or return why it can't start now (and record nothing)."""
        with self.lock:
            if refusal := self.refusal(person, kind):
                return refusal
            self.store.record_start(person, kind, self.clock())
        return None

    def refusal(self, person: Person, kind: UseKind) -> str | None:
        pool = self.pool_for(kind)
        now = self.clock()
        what = pool.name
        mine = self.store.starts_since(person, now - WINDOW, pool.kinds)
        allowed = pool.per_account if person.signed_in else pool.per_guest
        if len(mine) >= allowed:
            wait = in_words((mine[0] + WINDOW - now).total_seconds())
            if person.signed_in:
                return (
                    f"You've used your {allowed} {what} for this hour. "
                    f"The next one comes back in {wait}."
                )
            return (
                f"Guests get {allowed} {what} an hour, and they're used up. Sign in for "
                f"{pool.per_account} an hour, or try again in {wait}."
            )
        if not person.signed_in and (
            self.store.count_since(now - WINDOW, pool.kinds, guests_only=True) >= pool.all_guests
        ):
            return (
                f"Guests together get {pool.all_guests} {what} an hour, and they're used up. "
                f"Sign in for your own {pool.per_account} an hour."
            )
        if not person.signed_in and (
            self.store.count_since(now - DAY, pool.kinds, guests_only=True)
            >= pool.all_guests_per_day
        ):
            return (
                f"Guests together get {pool.all_guests_per_day} {what} a day, and they're "
                f"used up. Sign in for your own {pool.per_account} an hour."
            )
        if self.store.count_since(now - WINDOW, pool.kinds) >= pool.everyone:
            return (
                f"The app allows {pool.everyone} {what} an hour for everyone together, "
                "and they're used up. Please try again later this hour."
            )
        if self.store.count_since(now - DAY, pool.kinds) >= pool.everyone_per_day:
            return (
                f"The app allows {pool.everyone_per_day} {what} a day for everyone together, "
                "and they're used up. Please try again tomorrow."
            )
        if pool.spends_credits and self.searching_paused():
            return SEARCHING_PAUSED
        if pool.spends_credits and not person.signed_in:
            wait = self.guests_wait(now)
            if wait is not None:
                return GUESTS_PAUSED.format(wait=in_words(wait))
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
