"""Lumen as the app's AI: which model does which job, with backups.

Lumen has an OpenAI-compatible API. Steps are of three
kinds (core/steps.py says which each step is):

    fast     many calls that read and extract: the analysts, reading a posting, the website
             lookup, a company's values and interview steps
    careful  calls whose mistakes reach the reader: the writer, the talking points, practice
             interview feedback
    check    the fact-checker and the talking points' check, which must follow their
             sources over page text and memory

Each kind has an ordered list of models, best first. If a model is down, removed, not yet
acknowledged in the user's Lumen profile, or missing, the next one is used, so a change on
Lumen's side doesn't stop briefs. The brief says when a backup model wrote part of it. The
lists can be changed in .env (LUMEN_FAST_MODELS, LUMEN_CAREFUL_MODELS, LUMEN_CHECK_MODELS)
without touching code.
"""

import os
import re
import warnings
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, SecretStr

from firmfinds.ai.health import AIHealth
from firmfinds.ai.language_model import (
    BACKUP_NOTE_START,
    MAX_ANSWER_TOKENS,
    MODEL_DOWN,
    OUT_OF_COINS,
    ask_structured,
    is_busy,
)
from firmfinds.core.budget import Budget
from firmfinds.core.run_log import StepRecord
from firmfinds.core.steps import step_named

# Lumen's answers carry a "metadata" list where OpenAI's carry text, so the openai library
# warns while reading every answer. FirmFinds never reads that
# field; only this one warning is silenced, every other one still shows.
warnings.filterwarnings(
    "ignore",
    message=r"Pydantic serializer warnings:[\s\S]*field_name='metadata'",
    category=UserWarning,
)

LUMEN_BASE_URL = "https://lumen.ncsa.illinois.edu/v1"
# Chosen by measurement. With thinking off, a fact-check set of 20 planted errors and 10
# true claims, run twice, was perfect for qwen3.6-35b-a3b (9 s), ornith-1.0-35b
# (16 s), and qwen3.8-27b (17 s); glm-5.3 was perfect but timed out under load (578 s);
# deepseek-v4.1-flash wrote at about 30 tokens a second, making a brief run past its
# time limit. The fast list's first model answered a tool call and a structured answer
# correctly in 1.4 s. Backups measured the same way: beam-1.0 40/40 and 20/20,
# deepseek-v4-flash 39/40 and 20/20. Sorted by these results. Not
# listed: ornith-1.0-35b and nemotron-3-super-120b-a12b, which Lumen's profile page offers
# no way to acknowledge, so they would always be skipped.
BACKUP_MODELS = ("beam-1.0", "deepseek-v4-flash")
DEFAULT_MODELS = {
    "fast": ("qwen3.8-flash", "qwen3.6-35b-a3b", "qwen3.8-27b", *BACKUP_MODELS),
    "careful": ("qwen3.6-35b-a3b", "qwen3.8-27b", *BACKUP_MODELS),
    # Measured on 593 real claims and 109 planted errors from saved briefs, and on
    # evals/lumen_pressure.py's prompt injections: beam-1.0 caught 327 of 327,
    # removed 4.8% of real claims, flipped keep-or-remove on 2.2%, and got all 21 prompt
    # injections in 8.5 s; qwen3.6-35b-a3b caught 325, removed 7.2%, flipped on 6.4%, got 19
    # (it trusted its memory of Apple's CEO over the source), in about 6 s. glm-5.3 was
    # as accurate but 43 of 56 checks failed, at 70 s each.
    "check": ("beam-1.0", "qwen3.6-35b-a3b", "qwen3.8-27b", "deepseek-v4-flash"),
}
# Errors that mean "this model can't be used right now", so the next one is tried. An
# answer that still doesn't fit our format counts too: a different model may manage it.
UNAVAILABLE = (
    "model_not_found",
    "consent_required",
    "does not exist",
    "404",
    "unreadable answer",
    # The answer ran out of room, as beam-1.0 did by thinking through all 8,000 tokens
    # as the writer: another model may fit it.
    "length limit was reached",
    *MODEL_DOWN,  # "No healthy endpoints": the model is down
)


class ModelUnavailableError(Exception):
    """None of a job's models could be used."""


def job_of(step_name: str) -> str:
    """Which list of models answers a step (core/steps.py); "fast" for a name no step has."""
    step = step_named(step_name)
    return step.job if step else "fast"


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


def is_service_down(error: Exception) -> bool:
    """Whether a call failed because the AI service isn't answering (AIHealth), not
    because of this one call: coins spent, every model down, busy through every retry, or
    no answer in time ("Request timed out.") or at all ("Connection error.")."""
    text = str(error)
    return (
        isinstance(error, (ModelUnavailableError, TimeoutError))
        or is_busy(error)
        or any(word in text for word in OUT_OF_COINS)
        or "timed out" in text.lower()
        or "Connection error" in text
    )


# The number a step's name starts with: "9 ", "P2 ", "P5b ", "Q1 ".
STEP_NUMBER = re.compile(r"^[A-Z]?\d+[a-z]?\s+")


def step_title(step_name: str) -> str:
    """ "9 fact_check" -> "fact check"; "P2 talking_points" -> "talking points". A step whose
    name doesn't read well in a sentence has its own title (core/steps.py)."""
    step = step_named(step_name)
    return (step and step.title) or STEP_NUMBER.sub("", step_name).replace("_", " ")


class LumenLLM:
    """The app's AI through Lumen (the LanguageModel interface in ai/language_model.py)."""

    def __init__(
        self,
        api_key: str,
        budget: Budget,
        chat_for: Callable[[str], Any] | None = None,
        models: dict[str, tuple[str, ...]] | None = None,
        temperature: float | None = None,
        health: AIHealth | None = None,
    ):
        self.budget = budget
        self.health = health or AIHealth()  # the app passes its one record (ai/health.py)
        self.models = models or model_lists()
        self._chats: dict[str, Any] = {}  # model -> connection
        self._chat_for = chat_for or (lambda model: lumen_chat(api_key, model, temperature))
        self.downgrades: dict[str, str] = {}  # step name -> the backup model that answered

    def backup_note(self, steps: Callable[[str], bool] | None = None) -> str | None:
        """For the reliability notes: which steps a backup model wrote, if any; only the
        steps `steps` accepts, given one."""
        used = [
            f"{model} ({step_title(name)})"
            for name, model in self.downgrades.items()
            if steps is None or steps(name)
        ]
        return f"{BACKUP_NOTE_START}{', '.join(used)}." if used else None

    def chat(self, model: str) -> Any:
        if model not in self._chats:
            self._chats[model] = self._chat_for(model)
        return self._chats[model]

    def first_available[R](self, step: StepRecord, call: Callable[[Any], R]) -> R:
        """Run `call` with this step's models in order, moving on only when a model can't
        be used at all. The model that answered is recorded on the step, and in
        `downgrades` if it wasn't the job's first."""
        tried = []
        job = job_of(step.name)
        for model in self.models[job]:
            try:
                step.model = model
                answer = call(self.chat(model))
            except Exception as error:
                if not is_unavailable(error):
                    if is_service_down(error):
                        self.health.failed()
                    raise
                # A model that can't be used doesn't use up a call: a lookup has only one.
                self.budget.refund_llm_call()
                tried.append(f"{model} ({str(error)[:80]})")
                continue
            if model != self.models[job][0]:
                self.downgrades[step.name] = model
            self.health.answered()
            return answer
        self.health.failed()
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
            ),
        )


def lumen_chat(api_key: str, model: str, temperature: float | None = None) -> Any:
    """A chat connection to one Lumen model, with silent thinking off. Measured:
    for Qwen models, thinking made answers 3x longer and calls up to 3x slower; briefs then
    ran past the time limit. Models that don't think ignore the switch (measured: no errors,
    no change). beam-1.0 ignores it and thinks anyway unless its reasoning is also set to
    "minimal" (measured: the writer's answer ran past 8,000 tokens without it,
    and fit with it); every listed model accepts that setting. `temperature` None keeps
    each model's own default; 0 makes it pick its most likely words (practice feedback)."""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model,
        api_key=SecretStr(api_key),
        base_url=LUMEN_BASE_URL,
        max_retries=2,
        timeout=90,
        max_completion_tokens=MAX_ANSWER_TOKENS,
        reasoning_effort="minimal",
        temperature=temperature,
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )
