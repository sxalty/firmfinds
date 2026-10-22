"""Asking the AI: plain-word errors, unreadable answers, retries, and Gemini's wrapper."""

import pytest
from langchain_core.messages import AIMessage

from firmfinds.ai import language_model
from firmfinds.ai.language_model import GeminiLLM, ask_structured, call_patiently, plain_error
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import ClaimCheck, ClaimChecks
from firmfinds.core.run_log import StepRecord

ANSWER = ClaimChecks(checks=[ClaimCheck(claim_id=0, reason="States it.", verdict="supported")])


class FakeChat:
    def __init__(self, parsed=ANSWER, parsing_error=None):
        self.parsed, self.parsing_error = parsed, parsing_error

    def with_structured_output(self, schema, include_raw, **options):
        return self

    def invoke(self, messages):
        raw = AIMessage(
            content="", usage_metadata={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7}
        )
        return {"raw": raw, "parsed": self.parsed, "parsing_error": self.parsing_error}


def step() -> StepRecord:
    return StepRecord(name="9 fact_check", started_at="", input="")


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (BudgetExceeded("Tavily credit limit reached"), "Tavily credit limit reached"),
        (Exception("insufficient_quota"), "coins"),
        (Exception("403 consent_required"), "acknowledgement"),
        (Exception("503 UNAVAILABLE"), "busy"),
    ],
)
def test_errors_are_put_in_plain_words(error, words):
    assert words in plain_error(error)


def test_an_unreadable_answer_is_an_error_but_its_tokens_still_count():
    budget, record = Budget(), step()

    with pytest.raises(ValueError, match="unreadable answer"):
        ask_structured(FakeChat(None, "bad json"), ClaimChecks, "s", "u", record, budget)

    assert record.tokens == 7


def test_each_retry_waits_its_turn_under_the_per_minute_limit(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    turns = []
    budget = Budget()
    budget.before_llm_call = lambda: turns.append("slot")
    attempts = iter([Exception("503 UNAVAILABLE"), "answer"])

    def flaky():
        result = next(attempts)
        if isinstance(result, Exception):
            raise result
        return result

    assert call_patiently(flaky, budget, step()) == "answer"
    assert turns == ["slot"]


def test_gemini_answers_through_the_same_helpers(monkeypatch):
    monkeypatch.setattr(
        "langchain_google_genai.ChatGoogleGenerativeAI", lambda **options: FakeChat()
    )
    record = step()

    llm = GeminiLLM("test-key", Budget())

    assert llm.structured(ClaimChecks, "s", "u", record) == ANSWER
    assert record.model == language_model.GEMINI_MODEL
