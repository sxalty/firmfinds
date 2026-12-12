"""Limits for one run: Tavily credits, AI calls, and time."""

import threading
import time
from dataclasses import dataclass, field


class BudgetExceeded(Exception):
    """Raised when a run would go past its Tavily or AI call limit. Time raises nothing:
    steps check time_left() and skip or stop early."""


# ----- Budget -----


@dataclass
class Budget:
    """Per-run limits that keep one brief from using too many free credits."""

    max_credits: int = 15
    # A brief and the sheet cut from it share these: a brief takes about 18, and the sheet 4
    # (its values, leader pick, talking points and their check), plus up to 3
    # when a section comes out empty and they are written once more.
    max_llm_calls: int = 26
    max_seconds: float = 150
    # Extra credits the ReAct agents may spend on their own searches (page reads are free). The
    # People analyst has one of its own, so the others can't use up the shared pool before
    # it looks up leaders' titles.
    pool_credits: dict[str, float] = field(default_factory=lambda: {"people": 1, "analysts": 2})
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

    def refund_llm_call(self) -> None:
        with self._lock:
            self.llm_calls -= 1

    def add_tokens(self, tokens: int) -> None:
        with self._lock:
            self.tokens += tokens

    def time_left(self) -> float:
        return self.max_seconds - (time.monotonic() - self.started)
