"""What every route shares: the stores, the limits, and who is asking (2026-11-30).

create_app (web/app.py) makes one Server for the app; each route in routes/ is handed it by
FastAPI (`server: ServerDep`). Until then every route was written inside create_app, which
grew to one function of 510 lines.
"""

import contextlib
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, Request
from fastapi.responses import JSONResponse, Response

from firmfinds.accounts.briefs import BriefStore
from firmfinds.accounts.prep_packs import PackStore
from firmfinds.accounts.settings import SettingsStore
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import Person, Usage, UseKind, guest
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.discovery.websites import GetText
from firmfinds.jobs.sources import FetchJson
from firmfinds.research.run_stats import RunStatsStore
from firmfinds.research.shared_links import LinkStore
from firmfinds.web.pages import visitor_address
from firmfinds.web.runs import GuestSheets, MakeServices, ReadPostings, Refused, RunSlots

TOO_MANY_REQUESTS = "Too many requests. Please wait a minute, then try again."
SIGN_IN_TO_SAVE = "Sign in to keep your prep sheets on any device."
USAGE_UNAVAILABLE = (
    "Couldn't check your remaining uses right now, so nothing was started. "
    "Please try again in a minute."
)


class RequestRate:
    """At most `per_minute` requests a minute per visitor, for cheap routes that still read
    the database. Only the most recent `max_visitors` visitors are remembered, so made-up
    addresses can't grow it without end."""

    def __init__(self, per_minute: int, max_visitors: int = 5000, clock=time.monotonic):
        self.per_minute = per_minute
        self.max_visitors = max_visitors
        self.clock = clock
        self.recent: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self.lock:
            times = self.recent.pop(key, None) or deque()
            while times and times[0] <= now - 60:
                times.popleft()
            self.recent[key] = times  # re-added last: the dict keeps recent visitors at the end
            if len(self.recent) > self.max_visitors:
                del self.recent[next(iter(self.recent))]
            if len(times) >= self.per_minute:
                return False
            times.append(now)
            return True


@dataclass
class Server:
    make_services: MakeServices
    usage: Usage
    sign_in: SignIn
    salt: str
    admins: set[str]  # accounts that may see the dashboard (ADMIN_USER_IDS)
    briefs: BriefStore
    shared_links: LinkStore
    run_stats: RunStatsStore
    preferences: SettingsStore
    packs: PackStore
    known_websites: KnownWebsites | None
    job_boards: FetchJson
    job_pages: GetText | None
    runs: RunSlots = field(default_factory=RunSlots)
    postings: ReadPostings = field(default_factory=ReadPostings)
    guest_sheets: GuestSheets = field(default_factory=GuestSheets)
    # The page asks for uses left a few times per sheet; 30 a minute is far more than that.
    limits_rate: RequestRate = field(default_factory=lambda: RequestRate(per_minute=30))
    known_rate: RequestRate = field(default_factory=lambda: RequestRate(per_minute=60))

    def person(self, request: Request) -> Person:
        """The signed-in account, or a guest known by network address."""
        signed_in = self.sign_in.person(request.headers.get("authorization"))
        return signed_in or guest(visitor_address(request), self.salt)

    def use(self, visitor: Person, kind: UseKind) -> None:
        """Record one use. Refused when the counts can't be read (503) or no use is left
        (429)."""
        try:
            refusal = self.usage.try_start(visitor, kind)
        except Exception:
            raise Refused(USAGE_UNAVAILABLE, 503) from None
        if refusal:
            raise Refused(refusal, 429)

    def allowed(self, visitor: Person, kind: UseKind) -> None:
        """Like `use`, refused when no use is left or the counts can't be read, but
        records nothing: the run records its use once it really starts."""
        try:
            refusal = self.usage.refusal(visitor, kind)
        except Exception:
            raise Refused(USAGE_UNAVAILABLE, 503) from None
        if refusal:
            raise Refused(refusal, 429)

    def charge_wrong_website(self, visitor: Person) -> None:
        """A website that turns out not to be the company's costs a website lookup, not a
        use; with no lookup left it costs the use, so trying sites is never free. Never
        hides the refusal itself."""
        with contextlib.suppress(Exception):
            if self.usage.try_start(visitor, "lookup"):
                self.usage.try_start(visitor, "research")

    def account(self, request: Request) -> str:
        """The signed-in account's id; Refused for guests and for too many requests."""
        visitor = self.person(request)
        if not visitor.user_id:
            raise Refused(SIGN_IN_TO_SAVE, 401)
        if not self.limits_rate.allow(visitor.key):
            raise Refused(TOO_MANY_REQUESTS, 429)
        return visitor.user_id


def server_of(request: Request) -> Server:
    return request.app.state.server


ServerDep = Annotated[Server, Depends(server_of)]


def or_unavailable(message: str, answer: Callable[[], Response]) -> Response:
    """The answer, or `message` with 503 when the database can't be reached."""
    try:
        return answer()
    except Exception:
        return JSONResponse({"error": message}, status_code=503)
