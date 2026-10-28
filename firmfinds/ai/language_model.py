"""Asking the AI for structured answers, with patient retries; the Gemini connection."""

import time
from collections.abc import Callable
from typing import Any, Protocol

from pydantic import BaseModel

from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.run_log import StepRecord

GEMINI_MODEL = "gemini-3.5-flash-lite"
# Every AI answer stops here: about twice the longest real answer (a full brief), so a
# prompt or web page that makes the model "babble on" can't run up a long, slow answer
# (Engorgio, ICLR 2025; OWASP LLM10:2025, unbounded consumption).
MAX_ANSWER_TOKENS = 8000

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
# Lumen: the model itself is down (2026-10-28 outage). Waiting doesn't help; the next model
# in the job's list is tried instead (ai/lumen.py).
MODEL_DOWN = ("No healthy endpoints",)
MIN_SECONDS_AFTER_WAIT = 20


def is_busy(error: Exception) -> bool:
    text = str(error)
    if any(word in text for word in OUT_OF_COINS + MODEL_DOWN):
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
            model=model,
            google_api_key=api_key,
            max_retries=2,
            timeout=90,
            max_output_tokens=MAX_ANSWER_TOKENS,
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
        from firmfinds.ai.react import react_loop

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
