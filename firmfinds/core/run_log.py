"""The run log: each step of a run as it happens, for the page's progress and the dashboard."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from firmfinds.core.budget import Budget

# ----- Run log -----


@dataclass
class StepRecord:
    name: str
    started_at: str
    input: str
    output: str = ""
    seconds: float = 0
    credits: float = 0
    tokens: int = 0
    llm_calls: int = 0
    retries: int = 0
    cache_hits: int = 0
    # Which AI model answered this step (with Lumen, it can differ between steps).
    model: str = ""
    error: str = ""
    # ReAct steps only: each turn's reason, action, and observation, and why it stopped.
    trace: list[dict] = field(default_factory=list)
    stop_reason: str = ""


def preview(value: Any, limit: int = 600) -> str:
    """A short, readable version of a step's input or output for the log."""
    if isinstance(value, BaseModel):
        value = value.model_dump()
    elif isinstance(value, list) and value and isinstance(value[0], BaseModel):
        value = [item.model_dump() for item in value]
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= limit else text[:limit] + f"… ({len(text)} chars)"


class RunLog:
    """Records every step of a run: the page shows them as progress, and the dashboard
    reads the run's totals and each step's errors and models."""

    def __init__(self, label: str, watch: Callable[[str, StepRecord], None] | None = None):
        """`watch`, if given, is told ("start" | "finish", step) as steps run (the web page
        uses it to show progress)."""
        self.label = label
        self.watch = watch
        self.started = datetime.now().astimezone()  # with its time zone (the dashboard)
        self.steps: list[StepRecord] = []
        self._lock = threading.Lock()

    @contextmanager
    def step(self, name: str, step_input: Any) -> Iterator[StepRecord]:
        record = StepRecord(
            name=name,
            started_at=datetime.now().isoformat(timespec="seconds"),
            input=preview(step_input),
        )
        start = time.monotonic()
        if self.watch:
            self.watch("start", record)
        try:
            yield record
        except Exception as error:
            record.error = f"{type(error).__name__}: {error}"
            raise
        finally:
            record.seconds = round(time.monotonic() - start, 2)
            with self._lock:
                self.steps.append(record)
            if self.watch:
                self.watch("finish", record)

    def as_dict(self, budget: Budget) -> dict:
        """The run as the dashboard reads it: label, start, totals, and every step."""
        return {
            "label": self.label,
            "started": self.started.isoformat(timespec="seconds"),
            "totals": {
                "seconds": round(budget.max_seconds - budget.time_left(), 1),
                "tavily_credits": budget.credits_used,
                "ai_calls": budget.llm_calls,
                "ai_tokens": budget.tokens,
            },
            "steps": [asdict(step) for step in self.steps],
        }
