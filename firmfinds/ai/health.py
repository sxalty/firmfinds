"""Whether the AI service is answering at all, from the app's own recent calls.

When it isn't (Lumen's coins are spent, every model is down, or it stays busy or silent
through every retry), a new prep sheet would spend its web searches and then fail at its
first AI call: an outage could use up the month's Tavily credits. So new sheets wait
(web/routes/prep.py), the website lookup skips its paid search (web/routes/website.py), and
the page says so (/api/limits). The next call the AI answers (reading a posting, a practice
answer) lifts the pause; with no calls at all it lifts after PAUSE_SECONDS, so a sheet can
try again."""

import threading
import time
from collections.abc import Callable

# Two calls failing in a row, not one: a single call can fail on one busy minute.
FAILURES_TO_PAUSE = 2
PAUSE_SECONDS = 600


class AIHealth:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.failures = 0  # whole-service failures since the AI last answered
        self.last_failure = 0.0

    def answered(self) -> None:
        with self.lock:
            self.failures = 0

    def failed(self) -> None:
        with self.lock:
            self.failures += 1
            self.last_failure = self.clock()

    def down(self) -> bool:
        with self.lock:
            return (
                self.failures >= FAILURES_TO_PAUSE
                and self.clock() - self.last_failure < PAUSE_SECONDS
            )


# The app's one record: every run makes its own LumenLLM (services.py).
AI_HEALTH = AIHealth()
