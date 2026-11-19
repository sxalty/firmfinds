"""Tavily search, with retries, a 24-hour cache (in the database, core/shared_searches.py;
there is none without one), and credits. Pages are read by the app itself
(research/page_reader.py), never by Tavily."""

import hashlib
import json
import time
from collections.abc import Callable
from typing import Any, Protocol

from firmfinds.core.budget import Budget
from firmfinds.core.models import SearchQuery, SearchResult
from firmfinds.core.run_log import StepRecord
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.core.urls import secure

# ----- Tavily -----


class Searcher(Protocol):
    def search(self, query: SearchQuery, step: StepRecord) -> list[SearchResult]: ...


class SearchService(Searcher, Protocol):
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
    """Tavily search with the shared cache, retries, and credit counting."""

    def __init__(
        self,
        api_key: str,
        budget: Budget,
        shared: SharedSearches | None = None,
        cache_hours: float = 24,
    ):
        from tavily import TavilyClient

        self.client = TavilyClient(api_key=api_key)
        self.budget = budget
        self.cache_seconds = cache_hours * 3600
        self.shared = shared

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
        if query.include_domains:
            params["include_domains"] = list(query.include_domains)
        response = self._call(params, step)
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

    def _call(self, params: dict, step: StepRecord) -> dict:
        """One search, from the 24-hour cache in the database when it's fresh. Only the
        database: Render's disk is wiped whenever the free server sleeps (2026-11-04:
        "rely on Supabase"). The key starts with "search" as it always has, so saved
        results stay valid."""
        cache_key = hashlib.sha256(
            json.dumps(["search", params], sort_keys=True).encode()
        ).hexdigest()
        if self.shared and (saved := self.shared.get(cache_key, self.cache_seconds)) is not None:
            step.cache_hits += 1
            return saved

        estimated_credits = 1  # a basic search; Tavily's answer says what it really cost
        self.budget.reserve_credits(estimated_credits)
        try:
            response = call_with_retries(lambda: self.client.search(**params), step)
        except Exception:
            self.budget.settle_credits(estimated_credits, 0)
            raise
        credits = (response.get("usage") or {}).get("credits", estimated_credits)
        self.budget.settle_credits(estimated_credits, credits)
        step.credits += credits

        if self.shared:
            self.shared.save(cache_key, response)
        return response
