"""A claim the fact-checker gave no verdict on hasn't been checked, so a reader must not be
left thinking it was. The "What this means" line may only use figures the brief still
shows, after the code checks and again after the fact-checker."""

import re

from firmfinds.ask.answer import Answer, AnswerSentence, SearchWords, answer_question
from firmfinds.core.models import (
    AnalystFindings,
    Brief,
    Bullet,
    ClaimCheck,
    ClaimChecks,
    Fact,
    Source,
)
from firmfinds.research.checks import check_brief
from firmfinds.research.fact_check import apply_checks, claims_to_check, unchecked_count
from firmfinds.research.graph import run_research
from tests.ask.test_answer import RAMP, ScriptedLLM, passage_id
from tests.fakes import FakeLLM, fake_brief, fake_services


def two_claims() -> Brief:
    return Brief(
        tldr=[
            Bullet(text="Acme sells software.", source_ids=[1]),
            Bullet(text="Acme bought Initech.", source_ids=[1]),
        ],
        financials=[],
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
    )


def test_a_claim_with_no_verdict_is_kept_but_marked_not_confirmed():
    brief = two_claims()
    claims = claims_to_check(brief)
    checks = [ClaimCheck(claim_id=0, reason="States it.", verdict="supported")]

    cleaned, removed = apply_checks(brief, claims, checks)

    assert [(b.text, b.tag) for b in cleaned.tldr] == [
        ("Acme sells software.", ""),
        ("Acme bought Initech.", "unconfirmed"),
    ]
    assert removed == []
    assert unchecked_count(claims, checks) == 1


def test_a_verdict_for_a_claim_that_does_not_exist_checks_nothing():
    brief = two_claims()
    claims = claims_to_check(brief)
    checks = [ClaimCheck(claim_id=99, reason="?", verdict="supported")]

    cleaned, _ = apply_checks(brief, claims, checks)

    assert [b.tag for b in cleaned.tldr] == ["unconfirmed", "unconfirmed"]
    assert unchecked_count(claims, checks) == 2


class SilentChecker(FakeLLM):
    """Answers the fact check with no verdicts at all, in the right shape."""

    def structured(self, schema, system, user, step):
        if schema is ClaimChecks:
            return ClaimChecks(checks=[])
        return super().structured(schema, system, user, step)


def test_an_empty_answer_from_the_fact_checker_is_told_to_the_reader(tmp_path):
    services, _ = fake_services(tmp_path, llm=SilentChecker())

    markdown = run_research("Acme", "acme.example", services)["markdown"]

    assert re.search(r"Acme sells monitoring software\.[^\n]*\*\*⚠ Partly confirmed\*\*", markdown)
    assert "The fact check gave no verdict on" in markdown


def test_a_full_answer_from_the_fact_checker_adds_no_warning(tmp_path):
    services, _ = fake_services(tmp_path)

    markdown = run_research("Acme", "acme.example", services)["markdown"]

    assert "Partly confirmed" not in markdown
    assert "no verdict" not in markdown


def test_ask_does_not_show_a_sentence_the_checker_skipped(tmp_path):
    llm = ScriptedLLM(
        SearchWords(companies=["Ramp"], words=["CEO"]),
        lambda sent: Answer(
            sentences=[
                AnswerSentence(
                    text="Eric Glyman runs Ramp.", passage_ids=[passage_id(sent, "Eric")]
                )
            ]
        ),
        ClaimChecks(checks=[]),
    )
    services, _ = fake_services(tmp_path, llm=llm)

    answer = answer_question("Who runs Ramp?", [RAMP], services)

    assert answer["sentences"] == [] and answer["removed"] == 1


# ----- "What this means" -----

SUMMARY = "Revenue of $2,684 million against a $40 billion valuation is modest."


def brief_with_summary(summary: str) -> Brief:
    return Brief(
        tldr=[],
        financials=[
            Bullet(text="Revenue: $2,684 million.", source_ids=[1], tag="reported"),
            Bullet(text="Valuation: $40 billion.", source_ids=[1], tag="estimate"),
        ],
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
        financial_summary=summary,
    )


def run_code_checks(summary: str) -> tuple[Brief, list[str]]:
    fact = Fact(
        section="financials", claim="Revenue $2,684 million, valued $40 billion", source_ids=[1]
    )
    source = Source(id=1, url="https://a.example", title="R", content="x", groups=["overview"])
    return check_brief(brief_with_summary(summary), [fact], [source])


def test_the_code_checks_keep_a_summary_of_figures_the_brief_shows():
    assert run_code_checks(SUMMARY)[0].financial_summary == SUMMARY


def test_the_code_checks_remove_a_summary_with_a_figure_the_brief_does_not_show():
    cleaned, removed = run_code_checks("Revenue of $2,684 million and a $90 billion valuation.")

    assert cleaned.financial_summary == ""
    assert any("90" in note for note in removed)


class WriterWithSummary(FakeLLM):
    """The analysts also report the valuation, so the code checks keep its line and only the
    fact-checker can remove it."""

    def run_agent(self, system, user, tools, finish, step, max_tool_calls, min_tool_calls=0):
        found = super().run_agent(system, user, tools, finish, step, max_tool_calls, min_tool_calls)
        if finish is AnalystFindings and any(f.section == "financials" for f in found.facts):
            found.facts.append(
                Fact(section="financials", claim="Acme is valued at $40 billion.", source_ids=[1])
            )
        return found

    def structured(self, schema, system, user, step):
        if schema is Brief:
            return fake_brief([]).model_copy(update={"financial_summary": SUMMARY})
        return super().structured(schema, system, user, step)


def test_the_summary_shows_when_its_figures_survive_the_fact_check(tmp_path):
    services, _ = fake_services(tmp_path, llm=WriterWithSummary())

    markdown = run_research("Acme", "a.example", services)["markdown"]

    assert "What this means" in markdown and "$40 billion valuation" in markdown


def test_the_summary_goes_when_the_fact_checker_removes_a_figure_it_relies_on(tmp_path):
    llm = WriterWithSummary(verdicts={"$40 billion": "contradicted"})
    services, _ = fake_services(tmp_path, llm=llm)

    markdown = run_research("Acme", "a.example", services)["markdown"]

    assert "What this means" not in markdown
    assert "Valuation: $40 billion" not in markdown.split("Reliability")[0]


class RecordingChecker(FakeLLM):
    """Keeps what the fact-checker was told; its writer can leave out the summary lines."""

    def __init__(self, without_summary: bool = False):
        super().__init__()
        self.without_summary = without_summary
        self.told = ""

    def structured(self, schema, system, user, step):
        if schema is ClaimChecks:
            self.told = user
        answer = super().structured(schema, system, user, step)
        if schema is Brief and self.without_summary:
            return answer.model_copy(update={"tldr": []})
        return answer


def test_the_fact_checker_is_told_which_company_the_brief_is_about(tmp_path):
    # Regression (2026-10-15): VNG AG, a German gas company, appeared in VNG's deals.
    llm = RecordingChecker()
    services, _ = fake_services(tmp_path, llm=llm)

    run_research("Acme", "acme.example", services)

    first_line = fake_brief([]).tldr[0].text
    assert llm.told.startswith(f"The brief is about Acme (https://acme.example): {first_line}\n")


def test_a_brief_with_no_summary_lines_is_still_fact_checked(tmp_path):
    llm = RecordingChecker(without_summary=True)
    services, _ = fake_services(tmp_path, llm=llm)

    run_research("Acme", "acme.example", services)

    assert llm.told.startswith("The brief is about Acme (https://acme.example): \n")


class BackupWriter(FakeLLM):
    def backup_note(self):
        return "The writing step used a backup AI model."


def test_the_reader_is_told_when_a_backup_model_was_used(tmp_path):
    services, _ = fake_services(tmp_path, llm=BackupWriter())

    markdown = run_research("Acme", "acme.example", services)["markdown"]

    assert "The writing step used a backup AI model." in markdown


def test_no_backup_note_when_none_was_used(tmp_path):
    services, _ = fake_services(tmp_path)

    markdown = run_research("Acme", "acme.example", services)["markdown"]

    assert "backup" not in markdown.lower() and "None" not in markdown
