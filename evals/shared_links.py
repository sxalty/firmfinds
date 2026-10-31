"""Measure what everyone's shared links save: one company researched twice, by two people.

    uv run python -m evals.shared_links "Company" website

Runs the real brief twice (Lumen and Tavily) the way the web app does: the first run
saves the links its brief cited, the second, as someone else, reuses them. Each run gets
its own empty page cache, so the 24-hour file cache can't hide what a run costs; only the
shared links carry over. Prints each run's Tavily calls and credits and how full the
brief is. Costs one full brief (~13 credits) plus the second run.
"""

import sys
import tempfile
import time
from pathlib import Path

from firmfinds.core.budget import Budget
from firmfinds.core.run_log import RunLog
from firmfinds.core.search import TavilyService
from firmfinds.research.graph import build_research_graph, research_input
from firmfinds.research.page_reader import OwnPageReader
from firmfinds.research.render import SECTION_TITLES, section_bullets
from firmfinds.research.shared_links import MemoryLinks
from firmfinds.services import Services, language_model, read_api_key
from firmfinds.web.app import reuse_shared_links, save_shared_links


class CountingTavily(TavilyService):
    """Tavily, counting the searches that reach it (not cached ones)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.searches = 0

    def search(self, query, step):
        before = step.credits
        results = super().search(query, step)
        self.searches += step.credits > before
        return results


def filled_sections(markdown: str) -> str:
    """How many bullets each fact section has, e.g. "TL;DR 4, Financial… 7"."""
    sections = section_bullets(markdown)
    return ", ".join(
        f"{title.split(' (')[0]} {len(sections.get(title, []))}"
        for title in SECTION_TITLES.values()
    )


def research_as(person: str, company: str, website: str, shared: MemoryLinks) -> dict:
    budget = Budget()
    search = CountingTavily(
        read_api_key("TAVILY_API_KEY"), budget, cache_dir=Path(tempfile.mkdtemp())
    )
    log = RunLog(f"{company} {person}", echo=lambda _: None)
    services = Services(
        search=OwnPageReader(search), llm=language_model(budget), budget=budget, log=log
    )
    start = research_input(company, website)
    started = time.monotonic()
    reuse_shared_links(start, shared, services)
    state = build_research_graph().invoke(start, context=services)
    if not start.get("shared_links"):
        save_shared_links(state, shared, services)
    return {
        "person": person,
        "reused": len(start.get("shared_links", [])),
        "searches": search.searches,
        "credits": budget.credits_used,
        "seconds": time.monotonic() - started,
        "sections": filled_sections(state.get("markdown", "")),
        "saved": len(shared.get(company, website).links) if shared.get(company, website) else 0,
    }


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 1
    company, website = sys.argv[1], sys.argv[2]
    shared = MemoryLinks()
    for person in ("first person", "second person"):
        run = research_as(person, company, website, shared)
        print(
            f"{run['person']}: reused {run['reused']} saved links · Tavily: "
            f"{run['searches']} searches = {run['credits']:g} credits · {run['seconds']:.0f} s"
        )
        print(f"    brief: {run['sections']} · links saved for next time: {run['saved']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
