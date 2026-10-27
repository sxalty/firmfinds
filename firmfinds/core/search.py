"""Tavily search and page reading, with retries, a 24-hour cache, and credits."""

import hashlib
import json
import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from firmfinds.core.budget import Budget
from firmfinds.core.models import SearchQuery, SearchResult
from firmfinds.core.run_log import StepRecord
from firmfinds.core.urls import secure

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
                url=secure(item["url"]),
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
