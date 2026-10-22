"""Limits for one run: Tavily credits, AI calls, time, and the per-minute AI rate."""

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field


class BudgetExceeded(Exception):
    """Raised when a run would go past its Tavily, AI call, or time limit."""


# ----- Rate limit -----

# Gemini's free tier allows 15 calls a minute (the owner's quota). One brief can use 14 in a
# minute, so back-to-back runs could go over; extra calls wait instead of failing.
GEMINI_CALLS_PER_MINUTE = 14
RATE_WINDOW_SECONDS = 60
WAIT_STEP_NAME = "0 waiting for the AI limit"


class RateLimiter:
    """Allows at most `max_calls` in any rolling window; acquire() waits for a free slot.
    Shared by every run in the app, because the quota is per API key, not per run."""

    def __init__(
        self, max_calls: int, window_seconds: float, clock=time.monotonic, sleep=time.sleep
    ):
        self.max_calls = max_calls
        self.window = window_seconds
        self.clock = clock
        self.sleep = sleep
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def seconds_until_free(self) -> float:
        with self._lock:
            return self._wait_locked(self.clock())

    def _wait_locked(self, now: float) -> float:
        while self._calls and now - self._calls[0] >= self.window:
            self._calls.popleft()
        if len(self._calls) < self.max_calls:
            return 0
        return self._calls[0] + self.window - now

    def acquire(self) -> None:
        while True:
            with self._lock:
                now = self.clock()
                wait = self._wait_locked(now)
                if wait == 0:
                    self._calls.append(now)
                    return
            self.sleep(wait)


gemini_rate = RateLimiter(GEMINI_CALLS_PER_MINUTE, RATE_WINDOW_SECONDS)


# ----- Budget -----


@dataclass
class Budget:
    """Per-run limits that keep one brief from using too many free credits."""

    max_credits: int = 15
    max_llm_calls: int = 25
    max_seconds: float = 150
    # Runs before each AI call, e.g. to wait for the per-minute limit (real runs only).
    before_llm_call: Callable[[], None] | None = field(default=None, repr=False)
    # Extra credits the ReAct agents may spend on their own searches and page reads. The
    # People analyst has one of its own, because the others once used up the shared pool
    # before it could look up leaders' titles.
    pool_credits: dict[str, float] = field(
        default_factory=lambda: {"people": 1, "analysts": 2, "reviewer": 1}
    )
    credits_used: float = 0
    llm_calls: int = 0
    tokens: int = 0
    started: float = field(default_factory=time.monotonic)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # Steps run in parallel, so each check and its deduction happen together under the
    # lock. Otherwise two steps could both claim the last credit.

    def reserve_credits(self, credits: float) -> None:
        with self._lock:
            if self.credits_used + credits > self.max_credits:
                raise BudgetExceeded(
                    f"Tavily limit reached ({self.credits_used:g}/{self.max_credits} credits)"
                )
            self.credits_used += credits

    def settle_credits(self, reserved: float, actual: float) -> None:
        """Replace a reservation with what the call really cost."""
        with self._lock:
            self.credits_used += actual - reserved

    def reserve_pool(self, pools: tuple[str, ...], credits: float) -> str:
        """Take credits from the first of `pools` that has enough; return its name."""
        with self._lock:
            for pool in pools:
                if self.pool_credits.get(pool, 0) >= credits:
                    self.pool_credits[pool] -= credits
                    return pool
            raise BudgetExceeded(f"extra search credits for the {pools[-1]} are used up")

    def refund_pool(self, pool: str, credits: float) -> None:
        with self._lock:
            self.pool_credits[pool] += credits

    def start_llm_call(self) -> None:
        with self._lock:
            if self.llm_calls >= self.max_llm_calls:
                raise BudgetExceeded(f"AI call limit reached ({self.max_llm_calls} calls)")
            self.llm_calls += 1
        if self.before_llm_call:
            self.before_llm_call()  # outside the lock, so parallel steps wait independently

    def add_tokens(self, tokens: int) -> None:
        with self._lock:
            self.tokens += tokens

    def time_left(self) -> float:
        return self.max_seconds - (time.monotonic() - self.started)
