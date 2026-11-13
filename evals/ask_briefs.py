"""Measure Ask your briefs on a frozen copy of 12 saved briefs (ask_cases.json).

    uv run python -m evals.ask_briefs [rounds]          # every question, the real AI
    uv run python -m evals.ask_briefs --refresh-searches # save step 1's plans for the tests

Two numbers per run, as the app answers (Lumen, 3 or 4 AI calls a question, no Tavily):
  reached   the expected brief lines among the lines the answer reads (the search)
  answered  the expected lines cited by a kept sentence (the whole answer)
A question expecting nothing must come back "Not found in your briefs"; any sentence is a
stretch. tests/ask/test_ask_cases.py checks the search on the saved plans with no AI.
"""

import json
import sys
from datetime import datetime
from pathlib import Path

from firmfinds.accounts.briefs import SavedBriefText
from firmfinds.ask.answer import (
    SEARCH_WORDS_SYSTEM,
    Passage,
    SearchWords,
    answer_question,
    ask_budget,
    passages_in,
    retrieve,
)
from firmfinds.core.run_log import RunLog
from firmfinds.services import real_services

CASES = Path(__file__).with_name("ask_cases.json")


def load_cases() -> dict:
    return json.loads(CASES.read_text())


def saved_briefs(cases: dict) -> list[SavedBriefText]:
    return [
        SavedBriefText(
            number,
            brief["company"],
            datetime.fromisoformat(brief["saved_at"]),
            {"markdown": brief["markdown"], "sources": brief["sources"]},
        )
        for number, brief in enumerate(cases["briefs"], start=1)
    ]


def matches(company: str, text: str, expected: dict) -> bool:
    return company == expected["company"] and expected["text"] in text


def reached(chosen: list[Passage], expect: list[dict]) -> list[bool]:
    """For each expected line: is it among the lines the answer reads?"""
    return [any(matches(p.company, p.text, e) for p in chosen) for e in expect]


def answered(answer: dict, expect: list[dict]) -> list[bool]:
    """For each expected line: does a kept sentence cite it? (The page's sources list the
    brief lines their sentences used.)"""
    cited = [(s["company"], line) for s in answer["sources"] for line in s["lines"]]
    return [any(matches(company, line, e) for company, line in cited) for e in expect]


def refresh_searches() -> None:
    """Step 1's plan for every question, saved in ask_cases.json for the tests."""
    cases = load_cases()
    for case in cases["questions"]:
        services = real_services("ask", ask_budget(), RunLog("eval", echo=lambda _: None))
        with services.log.step("A1 search_words", case["question"]) as step:
            search = services.llm.structured(
                SearchWords, SEARCH_WORDS_SYSTEM, case["question"], step
            )
        case["search"] = search.model_dump()
        print(f"saved: {case['question']}")
    CASES.write_text(json.dumps(cases, indent=1, ensure_ascii=False) + "\n")


def run_round(cases: dict, saved: list[SavedBriefText]) -> dict[str, int]:
    passages = [p for brief in saved for p in passages_in(brief)]
    totals: dict[str, int] = dict.fromkeys(
        ("expected", "reached", "answered", "stretched", "tokens"), 0
    )
    for case in cases["questions"]:
        question, expect = case["question"], case["expect"]
        budget, log = ask_budget(), RunLog("eval", echo=lambda _: None)
        answer = answer_question(question, saved, real_services("ask", budget, log))
        plan = next((s.output for s in log.steps if s.name == "A1 search_words"), "")
        found = reached(retrieve(passages, question, SearchWords.model_validate_json(plan)), expect)
        used = answered(answer, expect)
        stretched = not expect and bool(answer["sentences"])
        totals["expected"] += len(expect)
        totals["reached"] += sum(found)
        totals["answered"] += sum(used)
        totals["stretched"] += stretched
        totals["tokens"] += budget.tokens
        missed = [
            e["company"] + ": " + e["text"] for e, ok in zip(expect, used, strict=True) if not ok
        ]
        mark = "STRETCHED" if stretched else f"{sum(used)}/{len(expect)}"
        print(f"[{mark}] {question} ({budget.tokens} tokens)")
        for e, ok in zip(expect, found, strict=True):
            if not ok:
                print(f"    not reached: {e['company']}: {e['text']}")
        for line in missed:
            print(f"    not answered: {line}")
        if stretched:
            for sentence in answer["sentences"]:
                print(f"    said: {sentence['text']}")
    return totals


def main() -> None:
    if "--refresh-searches" in sys.argv:
        refresh_searches()
        return
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    cases = load_cases()
    saved = saved_briefs(cases)
    none = sum(not case["expect"] for case in cases["questions"])
    for number in range(1, rounds + 1):
        totals = run_round(cases, saved)
        print(
            f"== round {number}: reached {totals['reached']}/{totals['expected']}, "
            f"answered {totals['answered']}/{totals['expected']}, "
            f"stretched {totals['stretched']}/{none} unanswerable, "
            f"{totals['tokens'] // len(cases['questions'])} tokens a question"
        )


if __name__ == "__main__":
    main()
