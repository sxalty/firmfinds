"""Outside services the workflow uses: Tavily, the AI, the budget, and the run log.

Every graph step receives these through LangGraph's runtime context, so tests
can swap in fakes without touching the workflow code.
"""

import hashlib
import json
import math
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from dotenv import load_dotenv
from pydantic import BaseModel

from company_brief.models import ResearchGroup, SearchQuery, SearchResult, SiteResult, Source
from company_brief.websites import verify_website

GEMINI_MODEL = "gemini-3.5-flash-lite"


class BudgetExceeded(Exception):
    """Raised when a run would go past its Tavily, AI call, or time limit."""


class MissingKeyError(Exception):
    """Raised when an API key is not set in .env."""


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
        self.started = datetime.now()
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

    def save(self, budget: Budget, extra_files: dict[str, str]) -> Path:
        """Write the log as JSON, plus extra files (sources, brief) next to it."""
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", self.label.lower()).strip("-")[:40] or "run"
        stem = f"{self.started:%Y-%m-%d_%H-%M-%S}_{slug}"
        log_path = self.runs_dir / f"{stem}.json"
        log = {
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
        log_path.write_text(json.dumps(log, indent=2))
        for suffix, content in extra_files.items():
            (self.runs_dir / f"{stem}_{suffix}").write_text(content)
        return log_path


# ----- Tavily -----


class SearchService(Protocol):
    def search(self, query: SearchQuery, step: StepRecord) -> list[SearchResult]: ...

    def extract(self, urls: list[str], step: StepRecord) -> dict[str, str]: ...


def _is_retryable(error: Exception) -> bool:
    """Bad keys, used-up credits, and bad requests won't fix themselves on retry."""
    permanent = (
        "InvalidAPIKeyError",
        "MissingAPIKeyError",
        "UsageLimitExceededError",
        "BadRequestError",
        "ForbiddenError",
        "BudgetExceeded",
    )
    return type(error).__name__ not in permanent


def call_with_retries(action: Callable[[], Any], step: StepRecord, attempts: int = 3) -> Any:
    """Run action, retrying temporary failures with growing waits (1s, then 2s)."""
    for attempt in range(attempts):
        try:
            return action()
        except Exception as error:
            if attempt == attempts - 1 or not _is_retryable(error):
                raise
            step.retries += 1
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


class TavilyService:
    """Tavily search and extract with a local cache, retries, and credit counting."""

    def __init__(
        self,
        api_key: str,
        budget: Budget,
        cache_dir: Path = Path(".cache/tavily"),
        cache_hours: float = 24,
    ):
        from tavily import TavilyClient

        self.client = TavilyClient(api_key=api_key)
        self.budget = budget
        self.cache_dir = cache_dir
        self.cache_seconds = cache_hours * 3600

    def search(self, query: SearchQuery, step: StepRecord) -> list[SearchResult]:
        params = {
            "query": query.query,
            "search_depth": "basic",
            "topic": query.topic,
            "max_results": 6,
            "include_usage": True,
        }
        if query.time_range:
            params["time_range"] = query.time_range
        response = self._call("search", params, estimated_credits=1, step=step)
        return [
            SearchResult(
                group=query.group,
                query=query.query,
                url=item["url"],
                title=item.get("title") or item["url"],
                snippet=item.get("content", ""),
                score=item.get("score", 0),
                published_date=item.get("published_date"),
            )
            for item in response.get("results", [])
        ]

    def extract(self, urls: list[str], step: StepRecord) -> dict[str, str]:
        params = {
            "urls": urls,
            "extract_depth": "basic",
            "format": "markdown",
            "include_usage": True,
        }
        response = self._call(
            "extract", params, estimated_credits=math.ceil(len(urls) / 5), step=step
        )
        return {item["url"]: item.get("raw_content") or "" for item in response.get("results", [])}

    def _call(self, kind: str, params: dict, estimated_credits: float, step: StepRecord) -> dict:
        cache_key = hashlib.sha256(json.dumps([kind, params], sort_keys=True).encode()).hexdigest()
        cache_file = self.cache_dir / f"{kind}_{cache_key[:24]}.json"
        if cache_file.exists() and time.time() - cache_file.stat().st_mtime < self.cache_seconds:
            step.cache_hits += 1
            return json.loads(cache_file.read_text())

        self.budget.reserve_credits(estimated_credits)
        method = self.client.search if kind == "search" else self.client.extract
        try:
            response = call_with_retries(lambda: method(**params), step)
        except Exception:
            self.budget.settle_credits(estimated_credits, 0)
            raise
        credits = (response.get("usage") or {}).get("credits", estimated_credits)
        self.budget.settle_credits(estimated_credits, credits)
        step.credits += credits

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(response))
        return response


# ----- Gemini -----


class LanguageModel(Protocol):
    def structured[T: BaseModel](
        self, schema: type[T], system: str, user: str, step: StepRecord
    ) -> T: ...

    def run_agent[T: BaseModel](
        self,
        system: str,
        user: str,
        tools: list,
        finish: type[T],
        step: StepRecord,
        max_tool_calls: int,
        min_tool_calls: int = 0,
    ) -> T: ...


# Waits between tries when Gemini says it is overloaded ("503: high demand") or out of
# requests for the minute. Two quick tries weren't enough on 2026-10-16: two briefs
# failed after spending their search credits.
GEMINI_RETRY_WAITS = (5, 15, 30)
OVERLOADED = ("503", "UNAVAILABLE", "high demand", "overloaded", "backend unavailable")
OUT_OF_REQUESTS = ("429", "RESOURCE_EXHAUSTED", "rate_limit_exceeded")
# Lumen: the account's coins are spent. Waiting a minute won't help; they refill on a
# schedule, so this is never retried.
OUT_OF_COINS = ("insufficient_quota",)
MIN_SECONDS_AFTER_WAIT = 20


def is_busy(error: Exception) -> bool:
    text = str(error)
    if any(word in text for word in OUT_OF_COINS):
        return False
    return any(word in text for word in OVERLOADED + OUT_OF_REQUESTS)


def call_patiently[R](action: Callable[[], R], budget: Budget, step: StepRecord) -> R:
    """Run an AI call; when the model is busy, wait and try again while the run has time."""
    for wait in (*GEMINI_RETRY_WAITS, None):
        try:
            return action()
        except Exception as error:
            if wait is None or not is_busy(error):
                raise
            if budget.time_left() < wait + MIN_SECONDS_AFTER_WAIT:
                raise
            step.retries += 1
            time.sleep(wait)
            if budget.before_llm_call:
                budget.before_llm_call()  # retries count against the per-minute limit too
    raise AssertionError("unreachable")


def plain_error(error: Exception) -> str:
    """What went wrong, in words a reader understands; the details stay in the run log."""
    text = str(error)
    if isinstance(error, BudgetExceeded):
        return text
    if any(word in text for word in OUT_OF_COINS):
        return "the AI's coins for this account ran out (they refill on a schedule)"
    if "consent_required" in text:
        return "an AI model needs a one-time acknowledgement in your Lumen profile"
    if any(word in text for word in OVERLOADED):
        return "the AI service was busy"
    if any(word in text for word in OUT_OF_REQUESTS):
        return "the AI's free requests ran out for the moment"
    if isinstance(error, TimeoutError) or "timed out" in text.lower():
        return "it took too long"
    return "something unexpected went wrong (details in the run log)"


def ask_structured[T: BaseModel](
    chat: Any,
    schema: type[T],
    system: str,
    user: str,
    step: StepRecord,
    budget: Budget,
    **options: Any,
) -> T:
    """One AI call whose answer must fit `schema`; counts the call and its tokens. Shared
    by every AI provider, so they behave the same."""
    budget.start_llm_call()
    step.llm_calls += 1
    runnable = chat.with_structured_output(schema, include_raw=True, **options)
    result = call_patiently(
        lambda: runnable.invoke([("system", system), ("human", user)]), budget, step
    )
    usage = getattr(result["raw"], "usage_metadata", None) or {}
    tokens = usage.get("total_tokens", 0)
    budget.add_tokens(tokens)
    step.tokens += tokens
    if result["parsed"] is None:
        raise ValueError(f"The AI returned an unreadable answer: {result['parsing_error']}")
    return result["parsed"]


class GeminiLLM:
    """Gemini calls that return validated Pydantic objects and count tokens."""

    def __init__(self, api_key: str, budget: Budget, model: str = GEMINI_MODEL):
        from langchain_google_genai import ChatGoogleGenerativeAI

        self.chat = ChatGoogleGenerativeAI(
            model=model, google_api_key=api_key, max_retries=2, timeout=90
        )
        self.budget = budget

    def structured[T: BaseModel](
        self, schema: type[T], system: str, user: str, step: StepRecord
    ) -> T:
        step.model = GEMINI_MODEL
        return ask_structured(self.chat, schema, system, user, step, self.budget)

    def run_agent[T: BaseModel](
        self,
        system: str,
        user: str,
        tools: list,
        finish: type[T],
        step: StepRecord,
        max_tool_calls: int,
        min_tool_calls: int = 0,
    ) -> T:
        from company_brief.react import react_loop

        step.model = GEMINI_MODEL
        return react_loop(
            self.chat,
            system,
            user,
            tools,
            finish,
            step,
            self.budget,
            max_tool_calls,
            min_tool_calls,
        )


# ----- Source numbering -----


class SourceRegistry:
    """Gives every source a unique [id], including pages the agents find mid-run.

    The analysts run in parallel, so numbering goes through a lock.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_url: dict[str, Source] = {}
        self._next_id = 1

    def seed(self, sources: list[Source]) -> None:
        with self._lock:
            for source in sources:
                self._by_url[source.url] = source
                self._next_id = max(self._next_id, source.id + 1)

    def add(
        self,
        url: str,
        title: str,
        content: str,
        group: ResearchGroup,
        published_date: str | None = None,
    ) -> Source:
        """Register a page, or update it if already known; returns it with its id."""
        with self._lock:
            source = self._by_url.get(url)
            if source is None:
                source = Source(
                    id=self._next_id,
                    url=url,
                    title=title,
                    groups=[group],
                    published_date=published_date,
                    content=content,
                )
                self._by_url[url] = source
                self._next_id += 1
            else:
                if group not in source.groups:
                    source.groups.append(group)
                if len(content) > len(source.content):
                    source.content = content
            return source


# ----- Bundle -----


@dataclass
class Services:
    search: SearchService
    llm: LanguageModel
    budget: Budget
    log: RunLog
    sources: SourceRegistry = field(default_factory=SourceRegistry)
    # Visits a company website and checks the name is on it (discovery only).
    check_site: Callable[[str | None, str], SiteResult] = verify_website


def read_api_key(name: str) -> str:
    load_dotenv()
    value = os.environ.get(name, "").strip()
    if not value:
        raise MissingKeyError(
            f"{name} is not set. Copy .env.example to .env and paste your key after {name}=."
        )
    return value


def discovery_budget() -> Budget:
    """3 searches + 1 page read, and 4 AI calls: extract, classify, estimate, websites."""
    return Budget(max_credits=6, max_llm_calls=4, max_seconds=90, pool_credits={})


def wait_for_gemini(log: RunLog, limiter: RateLimiter = gemini_rate) -> None:
    """Take a slot under the per-minute limit; a noticeable wait is logged as a step, so the
    web page can show "Waiting for the AI's per-minute limit"."""
    if limiter.seconds_until_free() < 1:
        limiter.acquire()
        return
    with log.step(WAIT_STEP_NAME, f"{limiter.seconds_until_free():.0f}s") as step:
        limiter.acquire()
        step.output = "slot free"


def real_services(label: str, budget: Budget | None = None, log: RunLog | None = None) -> Services:
    budget = budget or Budget()
    log = log or RunLog(label)
    budget.before_llm_call = lambda: wait_for_gemini(log)
    return Services(
        search=TavilyService(read_api_key("TAVILY_API_KEY"), budget),
        llm=language_model(budget),
        budget=budget,
        log=log,
    )


def language_model(budget: Budget) -> LanguageModel:
    """The AI the app uses, chosen by AI_PROVIDER in .env: "lumen" (the default, UIUC
    Lumen's models, set up in ai_models.py) or "gemini" (kept as a backup setting)."""
    load_dotenv()
    provider = os.environ.get("AI_PROVIDER", "lumen").strip().lower()
    if provider == "lumen":
        from company_brief.ai_models import LumenLLM

        return LumenLLM(read_api_key("LUMEN_API_KEY"), budget)
    if provider != "gemini":
        raise MissingKeyError(f'AI_PROVIDER is "{provider}"; use "lumen" or "gemini".')
    return GeminiLLM(read_api_key("GOOGLE_API_KEY"), budget)
