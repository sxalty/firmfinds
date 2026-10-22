"""App-wide limits kept in memory, for cheap actions that don't need an account.

Briefs and company searches are limited per person in the database (see usage.py). Only
website lookups are limited here: they cost one small AI call and rarely a search credit,
so a count that starts over when the server restarts is enough. Each limit can be changed
in the environment (e.g. LOOKUPS_PER_HOUR=100) without code.
"""

import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from dotenv import load_dotenv

HOUR = 3600


@dataclass(frozen=True)
class Limit:
    action: str  # the route it applies to
    setting: str  # the environment variable that changes it
    default: int
    seconds: int  # the rolling window
    message: str  # shown when reached; {n} is the limit, {wait} when to try again


LIMITS = (
    Limit(
        "website",
        "LOOKUPS_PER_HOUR",
        60,
        HOUR,
        "The app allows {n} website lookups an hour, and they're used up. Type the website "
        "instead, or try again in {wait}.",
    ),
)


def int_setting(name: str, default: int) -> int:
    """A whole number of 1 or more from the environment, or the default if unset."""
    text = os.environ.get(name, "").strip()
    if not text:
        return default
    if not text.isdigit() or int(text) < 1:
        raise ValueError(f"{name} must be a whole number of 1 or more, not {text!r}.")
    return int(text)


def in_words(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return "1 minute" if minutes == 1 else f"{minutes} minutes"
    hours = round(minutes / 60)
    return "about 1 hour" if hours == 1 else f"about {hours} hours"


class UsageLimits:
    """Counts each start within its rolling window, for everyone together."""

    def __init__(self, limits: tuple[Limit, ...] = LIMITS, clock: Callable[[], float] = time.time):
        load_dotenv()
        self.limits = [(limit, int_setting(limit.setting, limit.default)) for limit in limits]
        self.clock = clock
        self.started: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def try_start(self, action: str) -> str | None:
        """Count one start and return None, or return why it can't start now (and count
        nothing, so a refused try doesn't use up anything)."""
        now = self.clock()
        with self.lock:
            applying = [
                (limit, allowed, self.recent(limit, now))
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

    def recent(self, limit: Limit, now: float) -> deque[float]:
        """This limit's starts within its window, oldest first."""
        starts = self.started.setdefault(limit.setting, deque())
        while starts and starts[0] <= now - limit.seconds:
            starts.popleft()
        return starts
