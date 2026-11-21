"""Lumen's model per job, with fake models (no key, no coins)."""

import pytest
from langchain_core.messages import AIMessage

from firmfinds import services as services_module
from firmfinds.ai.language_model import BACKUP_NOTE_START, is_busy, plain_error
from firmfinds.ai.lumen import LumenLLM, ModelUnavailableError, job_of, model_lists, step_title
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


def lumen(chats: dict[str, FakeChat], careful=("first", "second")) -> LumenLLM:
    return LumenLLM(
        "sk-test",
        Budget(),
        chat_for=lambda model: chats[model],
        models={"fast": ("fast-model",), "careful": careful, "check": careful},
    )


DOWN = Exception("Error code: 503 - No healthy endpoints for model 'first'")


def fact_check_step() -> StepRecord:
    return StepRecord(name="9 fact_check", started_at="", input="")


def test_writing_and_checking_use_careful_models_and_the_rest_fast_ones():
    assert job_of("7 write_brief") == job_of("P2 talking_points") == "careful"
    assert job_of("9 fact_check") == "check"
    assert job_of("6 analyst (people)") == job_of("P1 read_posting") == "fast"
    assert job_of("website lookup") == "fast"


def test_an_unavailable_model_is_skipped_and_the_model_used_is_logged():
    # Lumen: "early access" models may be removed, and some need a one-time acknowledgement.
    chats = {
        "first": FakeChat([Exception("Error code: 404 - model_not_found")]),
        "second": FakeChat(),
    }
    step = fact_check_step()

    answer = lumen(chats).structured(ClaimChecks, "system", "user", step)

    assert answer == ANSWER
    assert step.model == "second"
    assert step.tokens == 12


def test_a_busy_model_is_retried_not_skipped():
    chats = {
        "first": FakeChat([Exception("Error code: 429 - rate_limit_exceeded")]),
        "second": FakeChat(),
    }
    step = fact_check_step()

    lumen(chats).structured(ClaimChecks, "system", "user", step)

    assert step.model == "first" and step.retries == 1
    assert chats["second"].calls == 0


def test_a_model_that_is_down_is_skipped_at_once_not_waited_for():
    # Regression (2026-10-28, Lumen outage): "No healthy endpoints" was read as busy, so
    # the writer waited 50 s on qwen3.6-35b-a3b, never tried qwen3.8-27b, and failed.
    down = Exception(
        "Error code: 503 - {'error': {'message': \"No healthy endpoints for model "
        "'qwen3.6-35b-a3b'\", 'type': 'service_unavailable'}}"
    )
    chats = {"first": FakeChat([down]), "second": FakeChat()}
    step = fact_check_step()

    answer = lumen(chats).structured(ClaimChecks, "system", "user", step)

    assert answer == ANSWER
    assert step.model == "second"
    assert step.retries == 0 and chats["first"].calls == 1
    assert not is_busy(down)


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


def test_an_answer_that_ran_out_of_room_is_tried_on_the_next_model():
    # Regression (2026-10-29): beam-1.0 thought through all 8,000 tokens as the writer,
    # and the brief failed instead of trying deepseek-v4-flash.
    too_long = Exception("Could not parse response content as the length limit was reached")
    llm = lumen({"first": FakeChat([too_long]), "second": FakeChat()})
    step = fact_check_step()

    assert llm.structured(ClaimChecks, "system", "user", step) == ANSWER
    assert step.model == "second"


def test_models_are_asked_for_minimal_reasoning_and_no_thinking():
    from firmfinds.ai.lumen import lumen_chat

    chat = lumen_chat("sk-test", "beam-1.0")

    assert chat.reasoning_effort == "minimal"
    assert chat.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}


def test_a_backup_model_is_noted_for_the_brief():
    # 2026-10-29: say the main model is down and the brief was downgraded.
    llm = lumen({"first": FakeChat([DOWN]), "second": FakeChat()})

    assert llm.backup_note() is None
    llm.structured(ClaimChecks, "system", "user", fact_check_step())

    note = llm.backup_note()
    assert note is not None and "main AI model was down" in note
    assert "second (fact check)" in note


def test_the_note_can_name_only_some_steps_by_their_plain_titles():
    # The brief names its own steps' backups, and a prep sheet its own (audit, 2026-11-20).
    llm = lumen({"first": FakeChat([DOWN, DOWN]), "second": FakeChat()})
    llm.structured(ClaimChecks, "system", "user", fact_check_step())
    llm.structured(ClaimChecks, "system", "user", StepRecord("P2 talking_points", "", ""))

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


def test_backups_are_sorted_by_fact_check_results_and_skip_unacknowledgeable_models():
    from firmfinds.ai.lumen import DEFAULT_MODELS

    for job in ("fast", "careful"):
        assert DEFAULT_MODELS[job][-2:] == ("beam-1.0", "deepseek-v4-flash")  # 40/40, 39/40
    for models in DEFAULT_MODELS.values():
        assert not {"ornith-1.0-35b", "nemotron-3-super-120b-a12b"} & set(models)


def test_model_lists_can_be_changed_in_env(monkeypatch):
    monkeypatch.setenv("LUMEN_CAREFUL_MODELS", "nemotron-3-super-120b-a12b, glm-5.3")
    monkeypatch.delenv("LUMEN_FAST_MODELS", raising=False)

    lists = model_lists()

    assert lists["careful"] == ("nemotron-3-super-120b-a12b", "glm-5.3")
    assert lists["fast"][0] == "qwen3.8-flash"  # the default


def test_the_app_asks_lumen(monkeypatch):
    monkeypatch.setattr(services_module, "load_dotenv", lambda: None)
    monkeypatch.setenv("LUMEN_API_KEY", "sk-test")

    assert isinstance(language_model(Budget()), LumenLLM)


def test_practice_feedback_is_steady_and_briefs_keep_each_models_default(monkeypatch):
    # The same answer gets the same feedback (Ask your briefs, until 2026-11-17: at the
    # default, "raised money in 2026" found Notion in 9 of 10 runs).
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


def test_an_unreadable_answer_is_tried_on_the_next_model():
    # Regression (Datadog brief on Lumen): one model's answer didn't fit the Brief format.
    chats = {
        "first": FakeChat([ValueError("The AI returned an unreadable answer: 10 errors")]),
        "second": FakeChat(),
    }
    step = fact_check_step()

    assert lumen(chats).structured(ClaimChecks, "system", "user", step) == ANSWER
    assert step.model == "second"


def test_the_fact_checker_uses_its_own_models_with_the_writers_as_backup(monkeypatch):
    for job in ("FAST", "CAREFUL", "CHECK", "ANSWER"):
        monkeypatch.delenv(f"LUMEN_{job}_MODELS", raising=False)

    lists = model_lists()

    assert lists["check"][0] == "beam-1.0"
    assert lists["careful"][0] in lists["check"][1:]  # still works if beam-1.0 is down
    assert lists["careful"][0] == "qwen3.6-35b-a3b"  # the writer didn't change
