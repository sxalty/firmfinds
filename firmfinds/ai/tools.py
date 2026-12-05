"""Tools the ReAct agents can call. Each schema's docstring is what the model reads.

Every tool takes a `reason`: the agent's reasoning step, written before it acts.
SearchWeb spends credits from a named pool in the Budget; ReadPage is free, since the app
reads pages itself (research/page_reader.py).
"""

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from firmfinds.ai.react import AgentTool
from firmfinds.core.chunks import focus
from firmfinds.core.models import ResearchGroup, SearchQuery, Source, reading_questions
from firmfinds.core.pages import MAX_PAGE_CHARS, readable_text
from firmfinds.core.run_log import StepRecord
from firmfinds.core.urls import is_weak_financial_source

if TYPE_CHECKING:  # only for type hints: services.py imports this folder
    from firmfinds.services import Services

REASON = Field(description="Your reasoning: what is missing and why this action should help.")


class SearchWeb(BaseModel):
    """Search the web for important information missing from your sources. Costs 1 shared
    credit. Results come back numbered [id]; cite those ids like any source."""

    query: str = Field(description="A specific search query, including the company name.")
    reason: str = REASON


class ReadPage(BaseModel):
    """Read the full text of a web page, usually one returned by SearchWeb, when its
    snippet is not enough. Free: it uses no credits."""

    url: str = Field(description="The page's full https:// URL.")
    reason: str = REASON


def describe(source: Source, content: str) -> str:
    date = f" published {source.published_date}" if source.published_date else ""
    return f"[{source.id}] {source.title} ({source.url}){date}\n{content}"


def web_tools(
    services: "Services", pools: tuple[str, ...], group: ResearchGroup, touched: list[Source]
) -> list[AgentTool]:
    """SearchWeb, paid from the first of `pools` with credit left, and ReadPage, which is
    free. Sources they find are numbered and added to `touched`."""
    budget = services.budget

    def remember(source: Source) -> Source:
        if source not in touched:
            touched.append(source)
        return source

    def pay_from_pool(step: StepRecord, call: Callable[[], Any]) -> Any:
        """Reserve 1 pool credit, run the call, and refund what it did not cost (cache hits
        and failures are free)."""
        pool = budget.reserve_pool(pools, 1)
        credits_before = step.credits
        try:
            return call()
        finally:
            budget.refund_pool(pool, 1 - (step.credits - credits_before))

    def search_web(args: SearchWeb, step: StepRecord) -> str:
        query = SearchQuery(group=group, query=args.query)
        results = pay_from_pool(step, lambda: services.search.search(query, step))
        if group == "financials":
            results = [r for r in results if not is_weak_financial_source(r.url)]
        if not results:
            return "No results."
        found = [
            remember(services.sources.add(r.url, r.title, r.snippet, group, r.published_date))
            for r in results[:5]
        ]
        return "\n\n".join(describe(source, source.content[:400]) for source in found)

    def read_page(args: ReadPage, step: StepRecord) -> str:
        if not re.match(r"^https://[^\s/]+\.[^\s]+$", args.url):
            return "Refused: give a full https:// URL."
        if group == "financials" and is_weak_financial_source(args.url):
            return "Refused: videos and social posts aren't used for financial facts."
        pages = services.search.extract([args.url], step)
        text = readable_text(pages.get(args.url, ""), MAX_PAGE_CHARS)
        if not text:
            return "Could not read that page (blocked, empty, or needs JavaScript)."
        source = remember(services.sources.add(args.url, args.url, text, group))
        return describe(source, focus(text, [args.reason, *reading_questions(group)]))

    return [AgentTool(SearchWeb, search_web), AgentTool(ReadPage, read_page)]
