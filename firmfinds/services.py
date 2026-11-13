"""The services bundle every workflow step receives (search, AI, budget, log).

Every graph step receives these through LangGraph's runtime context, so tests
can swap in fakes without touching the workflow code."""

import os
from collections.abc import Callable
from dataclasses import dataclass, field

from dotenv import load_dotenv

from firmfinds.ai.language_model import LanguageModel
from firmfinds.ai.lumen import LumenLLM
from firmfinds.core.budget import Budget
from firmfinds.core.models import SiteResult
from firmfinds.core.run_log import RunLog
from firmfinds.core.search import SearchService, TavilyService
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.core.sources import SourceRegistry
from firmfinds.discovery.websites import verify_website
from firmfinds.research.page_reader import OwnPageReader
from firmfinds.research.wikipedia import Article, find_article


class MissingKeyError(Exception):
    """Raised when an API key is not set in .env."""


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
    # The company's Wikipedia article (research/wikipedia.py); None in tests, which must
    # never reach the real Wikipedia.
    find_article: Callable[[str, str], Article | None] | None = None
    # With an article, the overview search is skipped (1 credit); off to measure the
    # article alone.
    article_replaces_overview_search: bool = False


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


def real_services(
    label: str,
    budget: Budget | None = None,
    log: RunLog | None = None,
    shared_searches: SharedSearches | None = None,
) -> Services:
    """`shared_searches` keeps search results in the database (the live site); without it
    they are not kept at all."""
    budget = budget or Budget()
    log = log or RunLog(label)
    tavily = TavilyService(read_api_key("TAVILY_API_KEY"), budget, shared=shared_searches)
    return Services(
        # Tavily searches; pages are read by the app itself, never by Tavily.
        search=OwnPageReader(tavily),
        llm=language_model(budget, steady=label == "ask"),
        budget=budget,
        log=log,
        find_article=find_article,
        # Measured 2026-11-03 (Figma, Notion): the article without the overview search
        # kept accuracy and filled the TL;DR, for 1 credit less ("keep stage 2").
        article_replaces_overview_search=True,
    )


def language_model(budget: Budget, steady: bool = False) -> LanguageModel:
    """The AI the app uses: UIUC Lumen's models (DEFAULT_MODELS in ai/lumen.py). Steady
    (temperature 0) for Ask your briefs, so the same question gets the same answer: at
    each model's default, "raised money in 2026" found Notion's tender offer in 9 of 10
    runs (2026-11-13). Briefs keep the default their models were measured with."""
    return LumenLLM(read_api_key("LUMEN_API_KEY"), budget, temperature=0.0 if steady else None)
