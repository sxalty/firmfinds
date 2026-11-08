"""A claim the fact-checker would remove gets a second look (2026-11-07): it flipped
keep-or-remove on about 2% of real claims, so a true line could go by chance."""

import re

from firmfinds.core.models import ClaimCheck
from firmfinds.research.fact_check import after_second_look, marked_for_removal
from firmfinds.research.graph import run_research
from tests.fakes import FakeLLM, fake_services


def check(claim_id: int, verdict: str) -> ClaimCheck:
    return ClaimCheck(claim_id=claim_id, reason="why", verdict=verdict)  # type: ignore[arg-type]


def test_only_claims_marked_for_removal_are_looked_at_again():
    checks = [check(0, "supported"), check(1, "contradicted"), check(2, "partly")]
    assert marked_for_removal(checks + [check(3, "not_supported")]) == [1, 3]


def test_a_removal_the_second_look_repeats_stays_a_removal():
    merged = after_second_look(
        [check(0, "supported"), check(1, "not_supported")], [1], [check(0, "contradicted")]
    )
    assert [c.verdict for c in merged] == ["supported", "not_supported"]


def test_a_removal_the_second_look_doubts_is_kept_as_not_fully_confirmed():
    merged = after_second_look(
        [check(0, "contradicted"), check(1, "not_supported")],
        [0, 1],
        [
            check(0, "supported"),
            check(1, "partly"),
        ],
    )
    assert [c.verdict for c in merged] == ["partly", "partly"]
    assert merged[0].reason.startswith("Doubted on one of two checks")


def test_no_second_verdict_keeps_the_first():
    merged = after_second_look([check(0, "contradicted")], [0], [check(5, "supported")])
    assert [c.verdict for c in merged] == ["contradicted"]


class ChangesItsMind(FakeLLM):
    """Says "contradicted" for the launch the first time it sees it, "supported" after."""

    def __init__(self):
        super().__init__(verdicts={"Launched Acme AI": "contradicted"})
        self.fact_checks = 0

    def structured(self, schema, system, user, step):
        if schema.__name__ == "ClaimChecks":
            self.fact_checks += 1
            if self.fact_checks == 2:
                self.verdicts = {}
        return super().structured(schema, system, user, step)


def test_a_claim_doubted_once_reaches_the_brief_labeled(tmp_path):
    llm = ChangesItsMind()
    services, _ = fake_services(tmp_path, llm=llm)

    markdown = run_research("Acme", "acme.example", services)["markdown"]

    assert llm.fact_checks == 2
    assert re.search(r"- [^\n]*Launched Acme AI[^\n]*\*\*⚠ Partly confirmed\*\*", markdown)


def test_with_nothing_to_remove_there_is_no_second_call(tmp_path):
    llm = ChangesItsMind()
    llm.verdicts = {}
    services, _ = fake_services(tmp_path, llm=llm)

    run_research("Acme", "acme.example", services)

    assert llm.fact_checks == 1


def test_if_the_second_look_fails_the_first_look_stands(tmp_path):
    class SecondLookFails(FakeLLM):
        calls = 0

        def structured(self, schema, system, user, step):
            if schema.__name__ == "ClaimChecks":
                self.calls += 1
                if self.calls == 2:
                    raise TimeoutError("The AI timed out")
            return super().structured(schema, system, user, step)

    services, _ = fake_services(
        tmp_path, llm=SecondLookFails(verdicts={"Launched Acme AI": "contradicted"})
    )

    markdown = run_research("Acme", "acme.example", services)["markdown"]

    assert "Launched Acme AI" not in markdown.split("## Reliability notes")[0]
