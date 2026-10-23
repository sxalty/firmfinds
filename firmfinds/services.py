"""The services bundle every workflow step receives (search, AI, budget, log).

Every graph step receives these through LangGraph's runtime context, so tests
can swap in fakes without touching the workflow code."""

import os
from collections.abc import Callable
from dataclasses import dataclass, field

from dotenv import load_dotenv

from firmfinds.ai.language_model import GeminiLLM, LanguageModel
from firmfinds.core.budget import WAIT_STEP_NAME, Budget, RateLimiter, gemini_rate
from firmfinds.core.models import SiteResult
from firmfinds.core.run_log import RunLog
from firmfinds.core.search import SearchService, TavilyService
from firmfinds.core.sources import SourceRegistry
from firmfinds.discovery.websites import verify_website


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
        from firmfinds.ai.lumen import LumenLLM

        return LumenLLM(read_api_key("LUMEN_API_KEY"), budget)
    if provider != "gemini":
        raise MissingKeyError(f'AI_PROVIDER is "{provider}"; use "lumen" or "gemini".')
    return GeminiLLM(read_api_key("GOOGLE_API_KEY"), budget)
