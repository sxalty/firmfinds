"""The run log: every step's input, output, timing, and errors, saved to runs/."""

import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from firmfinds.core.budget import Budget

# ----- Run log -----

# Trace entries that record something other than a tool call.
NON_TOOL_TURNS = ("finish", "fallback", "no_tool_call")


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
    # Pages read directly instead of through Tavily, for free (research/page_reader.py).
    free_reads: int = 0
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
    """Records every step of a run and saves it to runs/ for debugging."""

    def __init__(
        self,
        label: str,
        runs_dir: Path = Path("runs"),
        echo: Callable = print,
        watch: Callable[[str, StepRecord], None] | None = None,
    ):
        """`watch`, if given, is told ("start" | "finish", step) as steps run (the web page
        uses it to show progress)."""
        self.label = label
        self.runs_dir = runs_dir
        self.echo = echo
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
            self.echo(self._summary_line(record))
            if self.watch:
                self.watch("finish", record)

    @staticmethod
    def _summary_line(record: StepRecord) -> str:
        parts = [f"{record.seconds:5.1f}s"]
        if record.credits:
            parts.append(f"{record.credits:g} credits")
        if record.cache_hits:
            parts.append(f"{record.cache_hits} cached")
        if record.llm_calls:
            parts.append(f"{record.tokens} tokens")
        if record.retries:
            parts.append(f"{record.retries} retries")
        actions = sum(1 for turn in record.trace if turn["action"] not in NON_TOOL_TURNS)
        if record.trace:
            parts.append(f"{actions} tool calls")
        status = f"FAILED {record.error}" if record.error else record.stop_reason or "ok"
        return f"  {record.name:<28} {', '.join(parts):<40} {status}"

    def as_dict(self, budget: Budget) -> dict:
        """The log as saved: label, start, totals, and every step."""
        return {
            "label": self.label,
            "started": self.started.isoformat(timespec="seconds"),
            "totals": {
                "seconds": round(budget.max_seconds - budget.time_left(), 1),
                "tavily_credits": budget.credits_used,
                "gemini_calls": budget.llm_calls,
                "gemini_tokens": budget.tokens,
            },
            "steps": [asdict(step) for step in self.steps],
        }

    def save(self, budget: Budget, extra_files: dict[str, str]) -> Path:
        """Write the log as JSON, plus extra files (sources, brief) next to it."""
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", self.label.lower()).strip("-")[:40] or "run"
        stem = f"{self.started:%Y-%m-%d_%H-%M-%S}_{slug}"
        log_path = self.runs_dir / f"{stem}.json"
        log_path.write_text(json.dumps(self.as_dict(budget), indent=2))
        for suffix, content in extra_files.items():
            (self.runs_dir / f"{stem}_{suffix}").write_text(content)
        return log_path
