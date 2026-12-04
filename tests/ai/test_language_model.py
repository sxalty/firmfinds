"""Asking the AI: plain-word errors, unreadable answers, and retries."""

import pytest
from langchain_core.messages import AIMessage

from firmfinds.ai.language_model import ask_structured, plain_error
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
        (Exception("503 UNAVAILABLE. {'error': {'code': 503}}"), "the AI service was busy"),
        (Exception("429 RESOURCE_EXHAUSTED"), "free requests ran out"),
        (TimeoutError("The AI timed out"), "it took too long"),
        (KeyError("x"), "something unexpected went wrong"),
    ],
)
def test_errors_are_put_in_plain_words(error, words):
    # Regression (Rappi, WSO2 briefs): readers saw "503 UNAVAILABLE. {'error': {...}}".
    assert words in plain_error(error)
    assert "{" not in plain_error(error)
    # Readers have no run log or Lumen profile to look in.
    assert "run log" not in plain_error(error) and "profile" not in plain_error(error)


def test_an_unreadable_answer_is_an_error_but_its_tokens_still_count():
    budget, record = Budget(), step()

    with pytest.raises(ValueError, match="unreadable answer"):
        ask_structured(FakeChat(None, "bad json"), ClaimChecks, "s", "u", record, budget)

    assert record.tokens == 7
