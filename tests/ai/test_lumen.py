"""Lumen's model per job, with fake models (no key, no coins)."""

import re

import pytest
from langchain_core.messages import AIMessage

from firmfinds import services as services_module
from firmfinds.ai.health import PAUSE_SECONDS, AIHealth
from firmfinds.ai.language_model import BACKUP_NOTE_START, is_busy, plain_error
from firmfinds.ai.lumen import (
    DEFAULT_MODELS,
    LumenLLM,
    ModelUnavailableError,
    job_of,
    model_lists,
    step_title,
)
from firmfinds.core.budget import Budget
from firmfinds.core.models import ClaimCheck, ClaimChecks
from firmfinds.core.run_log import StepRecord
from firmfinds.services import MissingKeyError, language_model

ANSWER = ClaimChecks(checks=[ClaimCheck(claim_id=0, reason="States it.", verdict="supported")])


class FakeChat:
    """A model that answers, or raises the given errors first, one per call."""

    def __init__(self, errors=()):
        self.errors = list(errors)
        self.calls = 0

    def with_structured_output(self, schema, include_raw, **options):
        assert options == {"method": "json_schema"}  # the server enforces our format
        return self

    def invoke(self, messages):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        raw = AIMessage(
            content="", usage_metadata={"input_tokens": 9, "output_tokens": 3, "total_tokens": 12}
        )
        return {"raw": raw, "parsed": ANSWER, "parsing_error": None}


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def lumen(chats: dict[str, FakeChat], careful=("first", "second"), budget=None) -> LumenLLM:
    return LumenLLM(
        "sk-test",
        budget or Budget(),
        chat_for=lambda model: chats[model],
        models={"fast": ("fast-model",), "careful": careful, "check": careful},
    )


DOWN = Exception("Error code: 503 - No healthy endpoints for model 'first'")


def fact_check_step() -> StepRecord:
    return StepRecord(name="9 fact_check")


def test_writing_and_checking_use_careful_models_and_the_rest_fast_ones():
    assert job_of("7 write_brief") == job_of("P2 talking_points") == "careful"
    assert job_of("9 fact_check") == "check"
    assert job_of("6 analyst (people)") == job_of("P1 read_posting") == "fast"
    assert job_of("website lookup") == "fast"


@pytest.mark.parametrize(
    "error",
    [
        # Lumen: "early access" models may be removed, and some need a one-time acknowledgement.
        Exception("Error code: 404 - model_not_found"),
        # Regression (a Lumen outage): "No healthy endpoints" was read as busy, so
        # the writer waited 50 s on qwen3.6-35b-a3b, never tried qwen3.8-27b, and failed.
        Exception(
            "Error code: 503 - {'error': {'message': \"No healthy endpoints for model "
            "'qwen3.6-35b-a3b'\", 'type': 'service_unavailable'}}"
        ),
        # Regression: beam-1.0 thought through all 8,000 tokens as the writer,
        # and the brief failed instead of trying deepseek-v4-flash.
        Exception("Could not parse response content as the length limit was reached"),
        # Regression (Datadog brief on Lumen): one model's answer didn't fit the Brief format.
        ValueError("The AI returned an unreadable answer: 10 errors"),
    ],
)
def test_an_unavailable_model_is_skipped_at_once_and_the_model_used_is_logged(error):
    chats = {"first": FakeChat([error]), "second": FakeChat()}
    step = fact_check_step()

    answer = lumen(chats).structured(ClaimChecks, "system", "user", step)

    assert answer == ANSWER
    assert step.model == "second" and step.tokens == 12
    assert chats["first"].calls == 1
    assert not is_busy(error)


def test_a_model_that_cant_be_used_gives_its_call_back_so_a_one_call_lookup_reaches_the_backup():
    # Regression: a lookup has one AI call and the down model used it up, so while the
    # first model was down every pasted posting came back unread.
    chats = {"first": FakeChat([DOWN]), "second": FakeChat()}
    budget = Budget(max_llm_calls=1)

    llm = lumen(chats, budget=budget)

    assert llm.structured(ClaimChecks, "system", "user", fact_check_step()) == ANSWER
    assert budget.llm_calls == 1


def test_a_busy_model_is_retried_not_skipped():
    chats = {
        "first": FakeChat([Exception("Error code: 429 - rate_limit_exceeded")]),
        "second": FakeChat(),
    }
    step = fact_check_step()

    lumen(chats).structured(ClaimChecks, "system", "user", step)

    assert step.model == "first" and chats["first"].calls == 2
    assert chats["second"].calls == 0


def test_other_errors_stop_instead_of_trying_another_model():
    chats = {"first": FakeChat([ValueError("bad request")]), "second": FakeChat()}

    with pytest.raises(ValueError):
        lumen(chats).structured(ClaimChecks, "system", "user", fact_check_step())
    assert chats["second"].calls == 0


def test_when_no_model_can_be_used_the_error_says_so():
    chats = {
        "first": FakeChat([Exception("consent_required")]),
        "second": FakeChat([Exception("model_not_found")]),
    }

    with pytest.raises(ModelUnavailableError, match="no Lumen model could be used"):
        lumen(chats).structured(ClaimChecks, "system", "user", fact_check_step())


def test_running_out_of_coins_is_explained_and_not_retried():
    error = Exception("Error code: 429 - {'code': 'insufficient_quota'}")

    assert not is_busy(error)
    assert "coins" in plain_error(error)
    assert "acknowledgement" in plain_error(Exception("403 consent_required"))


def test_models_are_asked_for_minimal_reasoning_and_no_thinking():
    from firmfinds.ai.lumen import lumen_chat

    chat = lumen_chat("sk-test", "beam-1.0")

    assert chat.reasoning_effort == "minimal"
    assert chat.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}


def test_a_backup_model_is_noted_for_the_brief():
    # Say the main model is down and the brief was downgraded.
    llm = lumen({"first": FakeChat([DOWN]), "second": FakeChat()})

    assert llm.backup_note() is None
    llm.structured(ClaimChecks, "system", "user", fact_check_step())

    note = llm.backup_note()
    assert note is not None and "main AI model was down" in note
    assert "second (fact check)" in note


def test_the_note_can_name_only_some_steps_by_their_plain_titles():
    # The brief names its own steps' backups, and a prep sheet its own.
    llm = lumen({"first": FakeChat([DOWN, DOWN]), "second": FakeChat()})
    llm.structured(ClaimChecks, "system", "user", fact_check_step())
    llm.structured(ClaimChecks, "system", "user", StepRecord("P2 talking_points"))

    sheet = llm.backup_note(lambda name: name.startswith("P"))
    brief = llm.backup_note(lambda name: name[:1].isdigit())

    assert sheet == f"{BACKUP_NOTE_START}second (talking points)."
    assert brief == f"{BACKUP_NOTE_START}second (fact check)."
    assert llm.backup_note(lambda name: False) is None
    assert step_title("P5b pick_values_and_steps") == "values and interview steps"
    assert step_title("6 analyst (people)") == "analyst (people)"


def test_the_main_model_answering_adds_no_note():
    llm = lumen({"first": FakeChat(), "second": FakeChat()})
    llm.structured(ClaimChecks, "system", "user", fact_check_step())

    assert llm.backup_note() is None


def test_the_default_lists_skip_unacknowledgeable_models():
    for models in DEFAULT_MODELS.values():
        assert not {"ornith-1.0-35b", "nemotron-3-super-120b-a12b"} & set(models)


def test_model_lists_can_be_changed_in_env(monkeypatch):
    monkeypatch.setenv("LUMEN_CAREFUL_MODELS", "nemotron-3-super-120b-a12b, glm-5.3")
    monkeypatch.delenv("LUMEN_FAST_MODELS", raising=False)

    lists = model_lists()

    assert lists["careful"] == ("nemotron-3-super-120b-a12b", "glm-5.3")
    assert lists["fast"] == DEFAULT_MODELS["fast"]  # not set: the default


def test_practice_feedback_is_steady_and_briefs_keep_each_models_default(monkeypatch):
    # The same answer gets the same feedback (at the default, a question found its line
    # in only 9 of 10 runs).
    monkeypatch.setattr(services_module, "load_dotenv", lambda: None)
    monkeypatch.setenv("LUMEN_API_KEY", "sk-test")
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")

    def temperature(label: str) -> object:
        llm = services_module.real_services(label).llm
        assert isinstance(llm, LumenLLM)
        return llm.chat("beam-1.0").temperature

    assert temperature("practice") == 0.0
    assert temperature("research") is None


def test_lumen_without_a_key_explains_what_to_add(monkeypatch):
    monkeypatch.setattr(services_module, "load_dotenv", lambda: None)
    monkeypatch.delenv("LUMEN_API_KEY", raising=False)

    with pytest.raises(MissingKeyError, match="LUMEN_API_KEY"):
        language_model(Budget())


def test_the_fact_checker_uses_its_own_models_with_the_writers_as_backup(monkeypatch):
    for job in ("FAST", "CAREFUL", "CHECK"):
        monkeypatch.delenv(f"LUMEN_{job}_MODELS", raising=False)

    lists = model_lists()

    assert lists["check"][0] != lists["careful"][0]
    assert lists["careful"][0] in lists["check"][1:]  # still works if its own model is down


OUT_OF_COINS = Exception("Error code: 429 - {'code': 'insufficient_quota'}")


@pytest.mark.parametrize(
    "error",
    [OUT_OF_COINS, Exception("Request timed out."), Exception("Connection error.")],
    ids=["coins spent", "no answer in time", "no connection"],
)
def test_the_ai_failing_twice_in_a_row_pauses_new_sheets_until_it_answers(error):
    """Regression: with Lumen's coins spent, every sheet still spent its web searches
    before its first AI call failed, so an outage could use up the month's credits."""
    now = [0.0]
    health = AIHealth(clock=lambda: now[0])
    chat = FakeChat([error, error])
    llm = LumenLLM("sk-test", Budget(), chat_for=lambda model: chat, health=health)

    for _ in range(2):
        with pytest.raises(Exception, match=re.escape(str(error))):
            llm.structured(ClaimChecks, "system", "user", StepRecord(name="Q1 read_posting"))
    assert health.down()

    now[0] += PAUSE_SECONDS  # nobody asked the AI meanwhile: the next sheet may try
    assert not health.down()
    now[0] = 0.0
    llm.structured(ClaimChecks, "system", "user", StepRecord(name="Q1 read_posting"))
    assert not health.down()  # it answered


def test_one_failed_call_or_a_bad_request_does_not_pause_sheets():
    health = AIHealth()
    chat = FakeChat([OUT_OF_COINS, ValueError("bad request"), ValueError("bad request")])
    llm = LumenLLM("sk-test", Budget(), chat_for=lambda model: chat, health=health)

    for expected in ("insufficient_quota", "bad request", "bad request"):
        with pytest.raises(Exception, match=expected):
            llm.structured(ClaimChecks, "system", "user", StepRecord(name="Q1 read_posting"))
    assert health.failures == 1 and not health.down()
