"""Usage limits for the public link: how many briefs, searches, and lookups may start.

Sized to the free allowances (measured 2026-10-21): a brief costs about 0.05 Lumen coins
(refilled at 0.1 an hour) and up to 15 Tavily credits (1,000 a month), so Tavily is the
tight one. Each limit can be changed in the environment (e.g. BRIEFS_PER_HOUR=6) without
code. Counts are kept in memory, so they start over when the server restarts.
"""

import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from dotenv import load_dotenv

HOUR = 3600
DAY = 24 * HOUR


@dataclass(frozen=True)
class Limit:
    action: str  # the route it applies to: "research", "discover", or "website"
    setting: str  # the environment variable that changes it
    default: int
    seconds: int  # the rolling window
    per_visitor: bool
    message: str  # shown when reached; {n} is the limit, {wait} when to try again


LIMITS = (
    Limit(
        "research",
        "BRIEFS_PER_VISITOR_PER_DAY",
        3,
        DAY,
        True,
        "You've used today's {n} briefs (each visitor gets {n} a day). Try again in {wait}.",
    ),
    Limit(
        "research",
        "BRIEFS_PER_HOUR",
        4,
        HOUR,
        False,
        "The app allows {n} briefs an hour for everyone together, and they're used up. "
        "Try again in {wait}.",
    ),
    Limit(
        "research",
        "BRIEFS_PER_DAY",
        10,
        DAY,
        False,
        "The app allows {n} briefs a day for everyone together, and they're used up. "
        "Try again in {wait}.",
    ),
    Limit(
        "discover",
        "DISCOVERIES_PER_DAY",
        10,
        DAY,
        False,
        "The app allows {n} company searches a day for everyone together, and they're used "
        "up. Try again in {wait}.",
    ),
    Limit(
        "website",
        "LOOKUPS_PER_HOUR",
        60,
        HOUR,
        False,
        "The app allows {n} website lookups an hour, and they're used up. Type the website "
        "instead, or try again in {wait}.",
    ),
)


def setting_value(limit: Limit) -> int:
    text = os.environ.get(limit.setting, "").strip()
    if not text:
        return limit.default
    if not text.isdigit() or int(text) < 1:
        raise ValueError(f"{limit.setting} must be a whole number of 1 or more, not {text!r}.")
    return int(text)


def in_words(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return "1 minute" if minutes == 1 else f"{minutes} minutes"
    hours = round(minutes / 60)
    return "about 1 hour" if hours == 1 else f"about {hours} hours"


class UsageLimits:
    """Counts each start within its rolling window, app-wide or per visitor."""

    def __init__(self, limits: tuple[Limit, ...] = LIMITS, clock: Callable[[], float] = time.time):
        load_dotenv()
        self.limits = [(limit, setting_value(limit)) for limit in limits]
        self.clock = clock
        self.started: dict[tuple[str, str], deque[float]] = {}
        self.lock = threading.Lock()

    def try_start(self, action: str, visitor: str) -> str | None:
        """Count one start and return None, or return why it can't start now (and count
        nothing, so a refused try doesn't use up anything)."""
        now = self.clock()
        with self.lock:
            applying = [
                (limit, allowed, self.recent(limit, visitor, now))
                for limit, allowed in self.limits
                if limit.action == action
            ]
            for limit, allowed, starts in applying:
                if len(starts) >= allowed:
                    wait = in_words(starts[0] + limit.seconds - now)
                    return limit.message.format(n=allowed, wait=wait)
            for _, _, starts in applying:
                starts.append(now)
        return None

    def recent(self, limit: Limit, visitor: str, now: float) -> deque[float]:
        """This limit's starts within its window, oldest first."""
        starts = self.started.setdefault(
            (limit.setting, visitor if limit.per_visitor else ""), deque()
        )
        while starts and starts[0] <= now - limit.seconds:
            starts.popleft()
        return starts
