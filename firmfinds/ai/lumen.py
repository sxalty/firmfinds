"""UIUC Lumen as the app's AI: which model does which job, with backups.

Lumen (NCSA, University of Illinois) has an OpenAI-compatible API. Steps are of two kinds:

    fast     many calls that read and extract: the analysts, discovery, website lookup
    careful  calls whose mistakes reach the reader: the writer, reviewer
    check    the fact-checker, which must follow its sources over page text and memory
    answer   Ask your briefs' answer and its check, which must trust the briefs over the
             model's own memory

Each kind has an ordered list of models, best first. If a model is down, removed, not yet
acknowledged in the user's Lumen profile, or missing, the next one is used, so a change on
Lumen's side doesn't stop briefs. The brief says when a backup model wrote part of it. The
lists can be changed in .env (LUMEN_FAST_MODELS, LUMEN_CAREFUL_MODELS, LUMEN_CHECK_MODELS)
without touching code.
"""

import os
import warnings
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, SecretStr

from firmfinds.ai.language_model import MAX_ANSWER_TOKENS, MODEL_DOWN, ask_structured
from firmfinds.core.budget import Budget
from firmfinds.core.run_log import StepRecord

# Lumen's answers carry a "metadata" list where OpenAI's carry text, so the openai library
# warns while reading every answer (debug round, 2026-11-01). FirmFinds never reads that
# field; only this one warning is silenced, every other one still shows.
warnings.filterwarnings(
    "ignore",
    message=r"Pydantic serializer warnings:[\s\S]*field_name='metadata'",
    category=UserWarning,
)

LUMEN_BASE_URL = "https://lumen.ncsa.illinois.edu/v1"
# Chosen 2026-10-21 by measurement. With thinking off, the fact-check set (2 rounds, 40
# planted errors, 20 true claims) was perfect for qwen3.6-35b-a3b (9 s), ornith-1.0-35b
# (16 s), and qwen3.8-27b (17 s); glm-5.3 was perfect but timed out under load (578 s);
# deepseek-v4.1-flash wrote at about 30 tokens a second, making a brief run past its
# time limit. The fast list's first model answered a tool call and a structured answer
# correctly in 1.4 s. Backups measured 2026-10-28: beam-1.0 40/40 and 20/20,
# deepseek-v4-flash 39/40 and 20/20. Sorted by these results (2026-10-29). Not
# listed: ornith-1.0-35b and nemotron-3-super-120b-a12b, which Lumen's profile page offers
# no way to acknowledge, so they were always skipped.
BACKUP_MODELS = ("beam-1.0", "deepseek-v4-flash")
DEFAULT_MODELS = {
    "fast": ("qwen3.8-flash", "qwen3.6-35b-a3b", "qwen3.8-27b", *BACKUP_MODELS),
    "careful": ("qwen3.6-35b-a3b", "qwen3.8-27b", *BACKUP_MODELS),
    # Measured 2026-11-04 on 593 real claims and 109 planted errors from saved briefs, with
    # evals/lumen_pressure.py and a comparison since removed: beam-1.0 caught 327 of 327,
    # removed 4.8% of real claims, flipped keep-or-remove on 2.2%, and got all 21 prompt
    # injections in 8.5 s; qwen3.6-35b-a3b caught 325, removed 7.2%, flipped on 6.4%, got 19
    # (it trusted its memory of Apple's CEO over the source), in about 6 s. glm-5.3 was
    # as accurate but 43 of 56 checks failed, at 70 s each.
    "check": ("beam-1.0", "qwen3.6-35b-a3b", "qwen3.8-27b", "deepseek-v4-flash"),
    # Ask your briefs' answer and its check, measured 2026-10-29 on 5 briefs: asked
    # each company's CEO, qwen3.8-27b and beam-1.0 named all three in 2 of 2 runs;
    # qwen3.6-35b-a3b left out Apple's new CEO in 3 of 3, and as the checker removed
    # "Apple CEO: John Ternus" once ("John Ternus, CEO" in the brief): its memory of Tim
    # Cook won. About 4 s each. beam-1.0 first since 2026-11-05: on the fact-check set it
    # kept all 33 true claims, where qwen3.8-27b wrongly removed 2, and costs less to run.
    "answer": ("beam-1.0", "qwen3.8-27b", "qwen3.6-35b-a3b", "deepseek-v4-flash"),
}
# Steps whose name starts with one of these are careful; every other step is fast.
# A prep pack's steps (prep/pack.py): its talking points are written like a brief and
# checked like one; reading the posting (P1) is a fast step.
CAREFUL_STEPS = ("7 write_brief", "11 expert_review", "P2 talking_points")
CHECK_STEPS = ("9 fact_check", "P3 check_talk")
ANSWER_STEPS = ("A2 answer", "A3 fact_check")
# Errors that mean "this model can't be used right now", so the next one is tried. An
# answer that still doesn't fit our format counts too: a different model may manage it.
UNAVAILABLE = (
    "model_not_found",
    "consent_required",
    "does not exist",
    "404",
    "unreadable answer",
    # The answer ran out of room, as beam-1.0 did by thinking through all 8,000 tokens
    # as the writer (2026-10-29): another model may fit it.
    "length limit was reached",
    *MODEL_DOWN,  # "No healthy endpoints": the model is down (2026-10-28 outage)
)


class ModelUnavailableError(Exception):
    """None of a job's models could be used."""


def job_of(step_name: str) -> str:
    if step_name.startswith(ANSWER_STEPS):
        return "answer"
    if step_name.startswith(CHECK_STEPS):
        return "check"
    return "careful" if step_name.startswith(CAREFUL_STEPS) else "fast"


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


def step_title(step_name: str) -> str:
    """ "9 fact_check" -> "fact check"; "6 analyst (people)" -> "analyst (people)"."""
    return step_name.lstrip("0123456789D ").replace("_", " ")


class LumenLLM:
    """The app's AI through Lumen (the LanguageModel interface in ai/language_model.py)."""

    def __init__(
        self,
        api_key: str,
        budget: Budget,
        chat_for: Callable[[str], Any] | None = None,
        models: dict[str, tuple[str, ...]] | None = None,
        temperature: float | None = None,
    ):
        self.budget = budget
        self.models = models or model_lists()
        self._chats: dict[str, Any] = {}  # model -> connection
        self._chat_for = chat_for or (lambda model: lumen_chat(api_key, model, temperature))
        self.downgrades: dict[str, str] = {}  # step name -> the backup model that answered

    def backup_note(self) -> str | None:
        """For the brief's reliability notes: which steps a backup model wrote, if any."""
        if not self.downgrades:
            return None
        used = ", ".join(f"{model} ({step_title(name)})" for name, model in self.downgrades.items())
        return f"The main AI model was down, so we downgraded to a backup model: {used}."

    def chat(self, model: str) -> Any:
        if model not in self._chats:
            self._chats[model] = self._chat_for(model)
        return self._chats[model]

    def first_available[R](self, step: StepRecord, call: Callable[[Any], R]) -> R:
        """Run `call` with this step's models in order, moving on only when a model can't
        be used at all. The model that answered is recorded in the run log, and in
        `downgrades` if it wasn't the job's first."""
        tried = []
        job = job_of(step.name)
        for model in self.models[job]:
            try:
                step.model = model
                answer = call(self.chat(model))
            except Exception as error:
                if not is_unavailable(error):
                    raise
                tried.append(f"{model} ({str(error)[:80]})")
                continue
            if model != self.models[job][0]:
                self.downgrades[step.name] = model
            return answer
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


def lumen_chat(api_key: str, model: str, temperature: float | None = None) -> Any:
    """A chat connection to one Lumen model, with silent thinking off. Measured 2026-10-21:
    for Qwen models, thinking made answers 3x longer and calls up to 3x slower; briefs then
    ran past the time limit. Models that don't think ignore the switch (measured: no errors,
    no change). beam-1.0 ignores it and thinks anyway unless its reasoning is also set to
    "minimal" (measured 2026-10-29: the writer's answer ran past 8,000 tokens without it,
    and fit with it); every listed model accepts that setting. `temperature` None keeps
    each model's own default; 0 makes it pick its most likely words (Ask your briefs)."""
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
