"""UIUC Lumen as the app's AI: which model does which job, with backups.

Lumen (NCSA, University of Illinois) has an OpenAI-compatible API. Steps are of two kinds:

    fast     many calls that read and extract: the analysts, discovery, website lookup
    careful  calls whose mistakes reach the reader: the writer, fact-checker, reviewer

Each kind has an ordered list of models. If a model is removed, not yet acknowledged in
the user's Lumen profile, or missing, the next one is used, so a change on Lumen's side
doesn't stop briefs. The lists can be changed in .env (LUMEN_FAST_MODELS,
LUMEN_CAREFUL_MODELS) without touching code.
"""

import os
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, SecretStr

from firmfinds.ai.language_model import MAX_ANSWER_TOKENS, MODEL_DOWN, ask_structured
from firmfinds.core.budget import Budget
from firmfinds.core.run_log import StepRecord

LUMEN_BASE_URL = "https://lumen.ncsa.illinois.edu/v1"
# Chosen 2026-10-21 by measurement. With thinking off, the fact-check set (2 rounds, 40
# planted errors, 20 true claims) was perfect for qwen3.6-35b-a3b (9 s), ornith-1.0-35b
# (16 s), and qwen3.8-27b (17 s); glm-5.3 was perfect but timed out under load (578 s);
# deepseek-v4.1-flash wrote at about 30 tokens a second, making a brief run past its
# time limit. The fast list's first model answered a tool call and a structured answer
# correctly in 1.4 s.
DEFAULT_MODELS = {
    "fast": ("qwen3.8-flash", "qwen3.6-35b-a3b", "nemotron-3-super-120b-a12b"),
    "careful": ("qwen3.6-35b-a3b", "qwen3.8-27b", "ornith-1.0-35b"),
}
# Steps whose name starts with one of these are careful; every other step is fast.
CAREFUL_STEPS = ("7 write_brief", "9 fact_check", "11 expert_review")
# Errors that mean "this model can't be used right now", so the next one is tried. An
# answer that still doesn't fit our format counts too: a different model may manage it.
UNAVAILABLE = (
    "model_not_found",
    "consent_required",
    "does not exist",
    "404",
    "unreadable answer",
    *MODEL_DOWN,  # "No healthy endpoints": the model is down (2026-10-28 outage)
)


class ModelUnavailableError(Exception):
    """None of a job's models could be used."""


def job_of(step_name: str) -> str:
    return "careful" if step_name.startswith(CAREFUL_STEPS) else "fast"


def thinking_for(job: str) -> bool:
    """Whether models think silently before answering, per job (LUMEN_THINKING_FAST /
    LUMEN_THINKING_CAREFUL = on or off; off by default). Measured 2026-10-21: for Qwen
    models, thinking made answers 3x longer and calls up to 3x slower; briefs then ran past
    the time limit, so the hidden reviewer was skipped."""
    return os.environ.get(f"LUMEN_THINKING_{job.upper()}", "off").strip().lower() == "on"


def model_lists() -> dict[str, tuple[str, ...]]:
    """The models for each job: from .env if set (comma-separated), else the defaults."""
    lists = {}
    for job, default in DEFAULT_MODELS.items():
        configured = os.environ.get(f"LUMEN_{job.upper()}_MODELS", "")
        names = tuple(name.strip() for name in configured.split(",") if name.strip())
        lists[job] = names or default
    return lists


def is_unavailable(error: Exception) -> bool:
    text = str(error)
    return any(word in text for word in UNAVAILABLE)


class LumenLLM:
    """The app's AI through Lumen. Same interface as GeminiLLM, so the rest of the app
    doesn't know which provider answers."""

    def __init__(
        self,
        api_key: str,
        budget: Budget,
        chat_for: Callable[[str, bool], Any] | None = None,
        models: dict[str, tuple[str, ...]] | None = None,
    ):
        self.budget = budget
        self.models = models or model_lists()
        self._chats: dict[tuple[str, bool], Any] = {}  # (model, thinking) -> connection
        self._chat_for = chat_for or (lambda model, thinking: lumen_chat(api_key, model, thinking))

    def chat(self, model: str, job: str) -> Any:
        key = (model, thinking_for(job))
        if key not in self._chats:
            self._chats[key] = self._chat_for(*key)
        return self._chats[key]

    def first_available[R](self, step: StepRecord, call: Callable[[Any], R]) -> R:
        """Run `call` with this step's models in order, moving on only when a model can't
        be used at all. The model that answered is recorded in the run log."""
        tried = []
        job = job_of(step.name)
        for model in self.models[job]:
            try:
                step.model = model
                return call(self.chat(model, job))
            except Exception as error:
                if not is_unavailable(error):
                    raise
                tried.append(f"{model} ({str(error)[:80]})")
        raise ModelUnavailableError(f"no Lumen model could be used: {'; '.join(tried)}")

    def structured[T: BaseModel](
        self, schema: type[T], system: str, user: str, step: StepRecord
    ) -> T:
        return self.first_available(
            step,
            lambda chat: ask_structured(
                # Schema-enforced: the server keeps the answer to our format while it is
                # written. Through a tool call, qwen3.6-35b-a3b wrote questions as
                # {"text": ...} and an unknown "fact" label, and the brief was unreadable.
                chat,
                schema,
                system,
                user,
                step,
                self.budget,
                method="json_schema",
            ),
        )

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

        return self.first_available(
            step,
            lambda chat: react_loop(
                chat,
                system,
                user,
                tools,
                finish,
                step,
                self.budget,
                max_tool_calls,
                min_tool_calls,
            ),
        )


def lumen_chat(api_key: str, model: str, thinking: bool = False) -> Any:
    """A chat connection to one Lumen model. Models that don't think silently ignore the
    thinking switch (measured: no errors, no change)."""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model,
        api_key=SecretStr(api_key),
        base_url=LUMEN_BASE_URL,
        max_retries=2,
        timeout=90,
        max_completion_tokens=MAX_ANSWER_TOKENS,
        extra_body={"chat_template_kwargs": {"enable_thinking": thinking}},
    )
