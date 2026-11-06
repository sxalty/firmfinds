"""Tools the ReAct agents can call. Each schema's docstring is what the model reads.

Every tool takes a `reason`: the agent's reasoning step, recorded in the run log.
Web tools spend credits from a named pool in the Budget; source tools are free.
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

MAX_MATCHES = 10
MAX_MATCHES_PER_SOURCE = 2
REASON = Field(description="Your reasoning: what is missing and why this action should help.")


class SearchWeb(BaseModel):
    """Search the web for important information missing from your sources. Costs 1 shared
    credit. Results come back numbered [id]; cite those ids like any source."""

    query: str = Field(description="A specific search query, including the company name.")
    reason: str = REASON


class ReadPage(BaseModel):
    """Read the full text of a web page, usually one returned by SearchWeb, when its
    snippet is not enough. Costs 1 shared credit."""

    url: str = Field(description="The page's full https:// URL.")
    reason: str = REASON


class ReadSource(BaseModel):
    """Read one numbered source. Free. A long source shows its opening and the parts that
    best match `looking_for`."""

    source_id: int
    looking_for: str = Field(
        default="", description="What you want to check in it, e.g. 'Q2 2026 revenue'."
    )
    reason: str = REASON


class FindInSources(BaseModel):
    """Find every place a word, name, or number appears in the sources. Free."""

    text: str = Field(description="Text to look for, e.g. 'market cap' or 'Lê-Quôc'.")
    reason: str = REASON


def describe(source: Source, content: str) -> str:
    date = f" published {source.published_date}" if source.published_date else ""
    return f"[{source.id}] {source.title} ({source.url}){date}\n{content}"


def web_tools(
    services: "Services", pools: tuple[str, ...], group: ResearchGroup, touched: list[Source]
) -> list[AgentTool]:
    """SearchWeb and ReadPage, paid from the first of `pools` with credit left. Sources
    they find are numbered and added to `touched`."""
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
        pages = pay_from_pool(step, lambda: services.search.extract([args.url], step))
        text = readable_text(pages.get(args.url, ""), MAX_PAGE_CHARS)
        if not text:
            return "Could not read that page (blocked, empty, or needs JavaScript)."
        source = remember(services.sources.add(args.url, args.url, text, group))
        return describe(source, focus(text, [args.reason, *reading_questions(group)]))

    return [AgentTool(SearchWeb, search_web), AgentTool(ReadPage, read_page)]


def source_tools(sources: list[Source]) -> list[AgentTool]:
    """ReadSource and FindInSources over sources already collected. Free."""
    by_id = {source.id: source for source in sources}

    def read_source(args: ReadSource, step: StepRecord) -> str:
        source = by_id.get(args.source_id)
        if source is None:
            return f"No source [{args.source_id}]. Valid ids: {sorted(by_id)}."
        about = args.looking_for or args.reason
        return describe(source, focus(source.content, about))

    def find_in_sources(args: FindInSources, step: StepRecord) -> str:
        needle = args.text.strip().lower()
        if len(needle) < 2:
            return "Refused: search for at least 2 characters."
        # At most 2 matches per source, so a common word can't fill the list from the
        # first sources and hide later ones (a real review missed a date in source [16]).
        pattern = re.compile(re.escape(needle), re.IGNORECASE)
        matches: list[str] = []
        not_shown: list[int] = []
        for source in sources:
            found = list(pattern.finditer(source.content))
            for match in found[:MAX_MATCHES_PER_SOURCE]:
                if len(matches) == MAX_MATCHES:
                    break
                text = source.content[max(0, match.start() - 150) : match.end() + 150]
                matches.append(f"[{source.id}] …{' '.join(text.split())}…")
            if len(found) > MAX_MATCHES_PER_SOURCE or (found and len(matches) == MAX_MATCHES):
                not_shown.append(source.id)
        if not matches:
            return f"“{args.text}” does not appear in any source."
        if not_shown:
            ids = ", ".join(f"[{i}]" for i in not_shown)
            matches.append(f"(Not all matches shown. Use ReadSource for the full text of {ids}.)")
        return "\n".join(matches)

    return [AgentTool(ReadSource, read_source), AgentTool(FindInSources, find_in_sources)]
