"""The run log: each step of a run as it happens, for the page's progress and the dashboard."""

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime

from firmfinds.core.budget import Budget


@dataclass
class StepRecord:
    name: str
    credits: float = 0
    tokens: int = 0
    # Which AI model answered this step (with Lumen, it can differ between steps).
    model: str = ""
    error: str = ""


class RunLog:
    """Records every step of a run: the page shows them as progress, and the dashboard
    reads the run's totals and each step's errors and models."""

    def __init__(self, watch: Callable[[str, StepRecord], None] | None = None):
        """`watch`, if given, is told ("start" | "finish", step) as steps run (the web page
        uses it to show progress)."""
        self.watch = watch
        self.started = datetime.now().astimezone()  # with its time zone (the dashboard)
        self.steps: list[StepRecord] = []
        self._lock = threading.Lock()

    @contextmanager
    def step(self, name: str) -> Iterator[StepRecord]:
        record = StepRecord(name=name)
        if self.watch:
            self.watch("start", record)
        try:
            yield record
        except Exception as error:
            record.error = f"{type(error).__name__}: {error}"
            raise
        finally:
            with self._lock:
                self.steps.append(record)
            if self.watch:
                self.watch("finish", record)

    def as_dict(self, budget: Budget) -> dict:
        """The run as the dashboard reads it: when it started, its totals, and every step."""
        return {
            "started": self.started.isoformat(timespec="seconds"),
            "totals": {
                "seconds": round(budget.max_seconds - budget.time_left(), 1),
                "tavily_credits": budget.credits_used,
                "ai_tokens": budget.tokens,
            },
            "steps": [asdict(step) for step in self.steps],
        }
