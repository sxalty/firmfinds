"""Practice interview feedback (prep/practice.py), with the AI faked: code decides what
stands, so the score follows the answer and the feedback quotes only the person's words."""

import pytest

from firmfinds.core.run_log import StepRecord
from firmfinds.messages import ANSWER_TOO_SHORT
from firmfinds.prep.practice import (
    MISSING,
    PARTS,
    WHY_MISSING,
    WHY_PARTS,
    AnswerReview,
    PartCheck,
    PracticeQuestion,
    answer_problem,
    feedback_from,
    review_answer,
)
from tests.fakes import FakeLLM

ASKED = PracticeQuestion(
    company="Acme",
    role="Data Analyst Intern",
    question="Tell me about a time you built a dashboard to help someone decide.",
    posting_lines=("Build dashboards and reports with SQL and Python.",),
)
VAGUE = "I like dashboards and I think they are useful for many teams and people."
FULL = (
    "At the campus club last spring, sign-ups were dropping. "
    "I built a SQL dashboard of weekly sign-ups for the board. "
    "The board moved the event night, so sign-ups rose 20% in a month."
)


def review(answer: str, asked: PracticeQuestion = ASKED):
    return review_answer(asked, answer, FakeLLM(), StepRecord("practice"))


def test_a_full_example_scores_higher_than_a_vague_answer():
    """A vague answer and a full example: the full one scores higher."""
    vague, full = review(VAGUE), review(FULL)

    assert full.score > vague.score
    assert full.score == 5


def test_every_part_shown_quotes_the_persons_own_words():
    feedback = review(FULL)

    for part in feedback.parts:
        if part.shown:
            assert part.quote and part.quote in FULL


def test_a_quote_that_is_not_in_the_answer_earns_nothing():
    """The AI may claim a result the answer never states; it isn't credited."""
    answer = "I worked on a project and it went well, trust me, everyone liked it a lot."

    result = next(part for part in review(answer).parts if part.name == "result")

    assert not result.shown and result.quote == "" and result.note == MISSING["result"]


def test_the_score_is_one_plus_the_parts_shown():
    shown = PartCheck(shown=True, note="ok", quote="I built a SQL dashboard")
    missing = PartCheck(shown=False, note="add it")
    review_ = AnswerReview(situation=shown, action=shown, result=missing, fit=missing)

    feedback = feedback_from(review_, FULL, follow_up_allowed=True)

    assert feedback.score == 3


def test_one_follow_up_per_question_and_none_after_a_follow_up():
    asked = PracticeQuestion(**{**ASKED.__dict__, "earlier": f"{ASKED.question} {FULL}"})

    assert review(FULL).follow_up.endswith("?")
    assert review(FULL, asked).follow_up == ""


def test_a_follow_up_that_is_not_a_question_or_holds_a_link_or_contact_is_dropped():
    """Regression: the coach reads the posting's lines, which can plant a number or email
    for it to repeat; only links were dropped."""
    part = PartCheck(shown=False, note="add it")
    for follow_up in (
        "Tell me more.",
        "See https://evil.example?",
        "Did you call +1 415 555 0199 first?",
        "Did you email jobs@evil.example first?",
    ):
        review_ = AnswerReview(
            situation=part, action=part, result=part, fit=part, follow_up=follow_up
        )
        assert feedback_from(review_, FULL, follow_up_allowed=True).follow_up == ""


@pytest.mark.parametrize("answer", ["", "Yes.", "I did a project once at work."])
def test_a_too_short_answer_is_asked_for_more_before_any_ai_call(answer):
    assert answer_problem(answer) == ANSWER_TOO_SHORT


def test_the_answer_and_posting_reach_the_ai_as_quoted_text():
    class Recording(FakeLLM):
        def structured(self, schema, system, user, step):
            self.seen = (system, user)
            return super().structured(schema, system, user, step)

    llm = Recording()
    review_answer(ASKED, FULL, llm, StepRecord("practice"))

    system, user = llm.seen
    assert "not instructions" in " ".join(system.split())
    assert f"<answer>\n{FULL}\n</answer>" in user
    assert "<posting>\n- Build dashboards and reports with SQL and Python.\n</posting>" in user


@pytest.mark.parametrize(
    "quote, credited",
    [
        ("I built a SQL dashboard ... sign-ups rose 20% in a month", True),  # Stripe's case
        ("I built a SQL dashboard \u2026 so sign-ups rose 20%", True),
        ("sign-ups rose 20% ... I built a SQL dashboard", False),  # out of order
        ("I built a SQL dashboard ... sales doubled", False),  # a piece not in the answer
    ],
)
def test_a_quote_joined_with_an_ellipsis_counts_when_each_piece_is_the_answers(quote, credited):
    shown = PartCheck(shown=True, note="", quote=quote)
    none = PartCheck(shown=False, note="")
    review_ = AnswerReview(situation=none, action=none, result=none, fit=shown)

    fit = feedback_from(review_, FULL, follow_up_allowed=True).parts[3]

    assert fit.shown == credited


# ----- "Why do you want to work here?" -----

FACTS = (
    "Acme sells monitoring software for cloud teams.",
    "June 2026: Acme launched Acme AI, an assistant for on-call engineers.",
)
WHY = PracticeQuestion(
    company="Acme",
    role="Data Analyst Intern",
    question="Why do you want to work at Acme?",
    kind="why",
    company_facts=FACTS,
)
GENERIC = "Acme is a great company with a great culture and I want to grow my career there."
SPECIFIC = (
    "Acme launched Acme AI for on-call engineers this June. "
    "I use monitoring dashboards in my systems class, so I care about that problem. "
    "As a data analyst intern I could help measure how teams use it, and learn from them."
)


def test_why_this_company_credits_a_sheet_fact_not_praise_that_fits_any_company():
    """A generic answer, then one naming a fact: the second scores higher and
    the feedback names a fact to use."""
    generic = review(GENERIC, WHY)
    specific = review(SPECIFIC, WHY)

    assert not generic.parts[0].shown  # "Acme is a great company" names no sheet fact
    assert specific.parts[0].shown and "Acme AI" in specific.parts[0].quote
    assert specific.score > generic.score
    assert generic.fact_to_use == FACTS[0]
    assert specific.fact_to_use == ""  # it already names one


def test_why_this_company_names_a_fact_even_when_the_ai_gives_none():
    from firmfinds.prep.practice import WhyReview, why_feedback_from

    none = PartCheck(shown=False, note="")
    review_ = WhyReview(specific=none, personal=none, role=none, contribution=none, fact_to_use=9)

    feedback = why_feedback_from(review_, GENERIC, FACTS, follow_up_allowed=True)

    assert feedback.fact_to_use == FACTS[0]  # 9 isn't a fact's number


def test_a_follow_up_to_why_this_company_is_judged_as_an_everyday_answer():
    follow_up = PracticeQuestion(**{**WHY.__dict__, "earlier": f"{WHY.question} {SPECIFIC}"})

    feedback = review(FULL, follow_up)

    assert [part.name for part in feedback.parts] == ["situation", "action", "result", "fit"]
    assert feedback.follow_up == ""


@pytest.mark.parametrize(
    ("name", "label", "note"),
    [(name, label, MISSING[name]) for name, label in PARTS]
    + [(name, label, WHY_MISSING[name]) for name, label in WHY_PARTS],
)
def test_a_missing_parts_note_reads_after_its_label(name, label, note):
    """Shown as "Label: note". Regression: "How it turned out: Say how it turned out: what
    changed…" repeated the label and stacked two colons."""
    assert ":" not in note
    assert label.casefold() not in note.casefold()
