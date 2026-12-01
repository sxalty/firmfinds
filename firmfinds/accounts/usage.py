"""What each person may start, kept in the database so restarts don't reset it.

Rules (2026-10-22; tightened 2026-10-23 after an abuse review):
- A prep sheet (the research behind it) is one use, from one pool: 6 an hour for an
  account and 3 for a guest; each comes back 60 minutes after it started.
- All guests together share 6 an hour. A guest is known only by their network address,
  which a visitor can fake, so per-guest limits are only for fairness; the shared guest
  pool is what holds (X-Forwarded-For spoofing CVEs 2025-2026; Kelly et al. 2021,
  "Denial of Wallet").
- Everyone together: at most 20 an hour and 40 a day (OWASP LLM10:2025, unbounded
  consumption). Nothing that searches starts when Tavily has fewer free credits left this
  month than one brief can spend (15): the month's credits are out.
- Website lookups (one small AI call; reading a posting counts as one) and their paid
  fallback search are counted the same way, with their own, smaller pools, and so are
  practice interview answers (2026-11-19), with a generous pool of their own.
- Guests can't take the day from accounts (security cycle, 2026-11-09: one guest script
  could use all 40 of a day's uses in 13 hours): all guests together get half of each
  pool's uses a day. No credits are held back from guests or kept in reserve any more
  (2026-11-19: "No need for Tavily limits"): guests were paused for days at a time
  near the month's end, so a classmate without an account couldn't try the site.

Checking and recording happen under one lock, so simultaneous requests can't all pass the
same check (Kettle 2023, race conditions). Without DATABASE_URL (tests, or a laptop
without Supabase), uses are kept in memory and start over when the server restarts.
"""

import hashlib
import ipaddress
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
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from firmfinds.accounts.limits import in_words, int_setting
from firmfinds.core.budget import Budget

UseKind = Literal["research", "lookup", "lookup_search", "practice"]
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
            ("research",),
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
        # Practice interview answers (2026-11-19): one AI call each and no search credits,
        # so generous, but bounded so one person can't tie up the shared AI.
        "practice": Pool(
            "practice answers",
            ("practice",),
            per_account=int_setting("PRACTICE_PER_HOUR_SIGNED_IN", 30),
            per_guest=int_setting("PRACTICE_PER_HOUR_GUEST", 20),
            all_guests=int_setting("PRACTICE_PER_HOUR_ALL_GUESTS", 100),
            everyone=int_setting("PRACTICE_PER_HOUR_ALL", 200),
            all_guests_per_day=int_setting("PRACTICE_PER_DAY_ALL_GUESTS", 500),
            everyone_per_day=int_setting("PRACTICE_PER_DAY_ALL", 1000),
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

    def run_as(
        self, user_id: str, query: LiteralString | sql.Composed, values: tuple
    ) -> list[tuple]:
        """A query on one account's rows, run as the firmfinds_account role, which
        row-level security limits to that account (db/schema.sql). The query still names
        the account; this is a second lock, so a query that loses its filter reads or
        changes nothing of anyone else's (2026-12-01). The role and the account last only
        until the transaction ends. The setup is one message (the account quoted by
        psycopg), as each trip to the database took about 50 ms from a laptop."""
        setup = sql.SQL(
            "SET LOCAL ROLE firmfinds_account; SELECT set_config('firmfinds.user_id', {}, true)"
        ).format(sql.Literal(user_id))
        with self.pool().connection() as db, db.transaction():
            db.execute(setup)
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
    hourly limits still apply. One read at a time: anyone asking during a read gets the
    last count rather than a second read (Tavily refuses reads that come too often)."""

    def __init__(self, api_key: str | None, clock: Callable[[], float] = time.monotonic):
        self.api_key = api_key
        self.clock = clock
        self.ask_again_at: float | None = None
        self.left: int | None = None
        self.asking = threading.Lock()

    def __call__(self) -> int | None:
        if not self.api_key:
            return None
        due = self.ask_again_at is None or self.clock() > self.ask_again_at
        if due and self.asking.acquire(blocking=False):
            try:
                answer = self.ask_tavily()
                if answer is not None:
                    self.left = answer
                self.ask_again_at = self.clock() + (300 if answer is not None else 60)
            finally:
                self.asking.release()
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


@dataclass(frozen=True)
class Allowance:
    """What the page shows: uses left this hour and when the next one comes back."""

    signed_in: bool
    email: str | None
    allowed: int
    used: int
    next_back_at: datetime | None  # when the oldest use this hour comes back
    signed_in_allowed: int  # shown to guests: "sign in for 6"
    # The month's search credits are out: new prep sheets wait for the reset, so the page
    # says so before anyone tries (2026-10-30).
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
    """Decides whether a prep sheet (its brief), a website lookup, a website search, or a
    practice answer may start, and records it."""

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
        # Fewer credits than one brief can spend means the month's credits are out.
        self.credit_reserve = int_setting("CREDIT_RESERVE", Budget().max_credits)
        # Checking and recording together, so simultaneous requests can't all pass.
        self.lock = threading.Lock()

    @property
    def signed_in_allowed(self) -> int:
        return self.pools["uses"].per_account

    def pool_for(self, kind: UseKind) -> Pool:
        return next(pool for pool in self.pools.values() if kind in pool.kinds)

    def allowance(self, person: Person) -> Allowance:
        """Prep sheets left for this person this hour."""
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
        """Whether Tavily's free credits this month are out. Unknown (its
        counter can't be read) counts as not paused, as in the check before each search."""
        left = self.credits_left()
        return left is not None and left < self.credit_reserve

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
        else:
            counter = limit("Tavily's credit counter", True, f"{left} search credits left.")
            reserve = self.credit_reserve
            if left < reserve:
                everyone = limit(
                    "Research for everyone",
                    False,
                    f"Paused: {left} credits left, fewer than one prep sheet can need "
                    f"({reserve}). It resumes when the credits start over on the 1st.",
                )
            else:
                everyone = limit("Research for everyone", True, f"Open: {left} credits left.")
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
                f"All {cap} used, so new prep sheets are refused. {back}",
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
                f"All {cap} used, so guests are refused. {back} Accounts can still build sheets.",
            )
        )
        return [counter, everyone, everyones_uses, guests_uses]

    def try_start(self, person: Person, kind: UseKind) -> str | None:
        """Record one use, or return why it can't start now (and record nothing). Tavily's
        credit count is read before taking the lock: the read can take seconds, and every
        other lookup, practice answer and sheet waited behind it (audit, 2026-11-20)."""
        paused = self.pool_for(kind).spends_credits and self.searching_paused()
        with self.lock:
            if refusal := self.refusal(person, kind, paused):
                return refusal
            self.store.record_start(person, kind, self.clock())
        return None

    def refusal(self, person: Person, kind: UseKind, paused: bool | None = None) -> str | None:
        """Why this person can't start a use of this kind now, or None. `paused` is
        whether the month's search credits are out, when the caller has already asked."""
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
        if pool.spends_credits and (self.searching_paused() if paused is None else paused):
            return SEARCHING_PAUSED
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
