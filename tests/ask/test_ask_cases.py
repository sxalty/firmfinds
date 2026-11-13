"""Ask your briefs' test set (evals/ask_cases.json): a frozen copy of 12 saved briefs
and 31 questions, with the brief lines a right answer uses. These tests check the search
(step 2) on step 1's saved plans, with no AI; `uv run python -m evals.ask_briefs` measures
the whole answer with the real AI."""

import pytest

from evals.ask_briefs import answered, load_cases, matches, reached, saved_briefs
from firmfinds.ask.answer import SearchWords, passages_in, retrieve

CASES = load_cases()
PASSAGES = [p for brief in saved_briefs(CASES) for p in passages_in(brief)]
ANSWERABLE = [case for case in CASES["questions"] if case["expect"]]
# Measured 2026-11-13 with the saved plans: 63 of 71 before word stems and the two turns,
# 68 after; 70 of 74 once example lines start with a brief's own labels ("Outlook:" found
# Lenovo's US$100 billion goal, which "Strategic Goals:" missed). Must not do worse.
MIN_REACHED = 70


def chosen_for(case: dict):
    return retrieve(PASSAGES, case["question"], SearchWords(**case["search"]))


@pytest.mark.parametrize("case", CASES["questions"], ids=lambda case: case["question"])
def test_every_expected_line_is_a_real_line_of_its_brief(case):
    # Guards the set itself: a typo in an expected line would count as a miss forever.
    for expected in case["expect"]:
        found = [p for p in PASSAGES if matches(p.company, p.text, expected)]
        assert found, f"no line of {expected['company']}'s brief has {expected['text']!r}"


def test_the_search_reaches_the_expected_lines():
    reached_lines = sum(sum(reached(chosen_for(case), case["expect"])) for case in ANSWERABLE)
    expected = sum(len(case["expect"]) for case in ANSWERABLE)

    assert reached_lines >= MIN_REACHED, f"reached {reached_lines}/{expected}"


@pytest.mark.parametrize(
    ("question", "line"),
    [
        # the year asked about (2026-11-13)
        ("Which companies raised money in 2026?", "January 2026 employee tender offer"),
        ("Who is the CEO of each of my companies?", "Jonas Dahlberg, Acting CEO"),
        ("Which companies are losing money?", "net loss was $1.07"),  # an example line
        ("Which companies are struggling?", "net loss was $1.07"),  # stems: losses = loss
        ("Which companies are in legal trouble?", "Settled with West Virginia"),  # stems
        ("What are the companies doing with AI?", "agent harness"),  # the rest by rank
        ("Tell me about my companies' goals", "US$100 billion company"),  # "Outlook:" label
    ],
)
def test_lines_that_were_once_missed_are_reached(question, line):
    case = next(case for case in CASES["questions"] if case["question"] == question)
    expect = [e for e in case["expect"] if e["text"] == line]

    assert expect and all(reached(chosen_for(case), expect))


def test_a_sentence_counts_as_answered_only_through_the_line_it_cites():
    expect = [{"company": "Notion", "text": "tender offer"}]
    cited = {"sources": [{"company": "Notion", "lines": ["Funding: a tender offer in 2026"]}]}
    other = {"sources": [{"company": "Sinch", "lines": ["Funding: a tender offer in 2026"]}]}

    assert answered(cited, expect) == [True]
    assert answered(other, expect) == [False]
