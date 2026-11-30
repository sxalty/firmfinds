"""How well a prep pack's talking points and questions are kept honest.

    uv run python -m evals.prep_talk          the code rule alone: free, no AI
    uv run python -m evals.prep_talk check    the code rule, then the AI check (Lumen)

The set (evals/prep_talk_cases.json) is talking points and questions for three real
briefs, some true to the pack's facts and some planted: an invented figure, date, name,
person or event, a figure taken from another fact, a contradiction, an exaggeration.
Like evals/fact_check.py, it reports how many planted ones are dropped and how many true
ones are kept.
"""

import json
import sys
from collections import Counter
from pathlib import Path

from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.core.steps import CHECK_TALK
from firmfinds.prep.pack import (
    UNAVAILABLE_LABEL,
    Line,
    PrepItem,
    PrepTalk,
    build_pack,
    checked_talk,
    read_brief,
    why_dropped,
)
from firmfinds.prep.posting import Posting

CASES = Path(__file__).parent / "prep_talk_cases.json"
ROOT = Path(__file__).parent.parent
QUESTIONS = ("recruiter_question", "manager_question")


class NoAI:
    """Stands in while a pack's facts are read: nothing is written or checked."""

    def structured(self, schema, system, user, step):
        return schema() if schema is PrepTalk else schema(checks=[])

    def backup_note(self, steps=None) -> None:
        return None


def load_packs() -> list[tuple[Posting, str, list[Line], list[dict]]]:
    """(posting, company, the pack's numbered facts, its cases) for each brief."""
    packs = []
    for pack in json.loads(CASES.read_text())["packs"]:
        fields = pack["posting"] | {"skills": tuple(pack["posting"]["skills"])}
        posting = Posting(**fields)
        log = RunLog("pack", echo=lambda _: None)
        brief = (ROOT / pack["brief"]).read_text()
        built = build_pack(posting, brief, NoAI(), log)
        packs.append((posting, posting.company, all_facts(built.facts, brief), pack["items"]))
    return packs


def all_facts(shown: list[Line], brief: str) -> list[Line]:
    """The pack's facts, then the brief's leaders and money lines it no longer shows (only
    two leaders and no outlook since 2026-11-19): the set was written when it showed them,
    and it tests the honesty rule, not which lines a sheet shows."""
    parts = read_brief(brief)
    more = [
        line
        for title in ("People to know", "Financial transparency")
        for line in parts.sections.get(title, [])
        if line not in shown and UNAVAILABLE_LABEL not in line.text
    ]
    return [*shown, *more]


def fact_numbers(case: dict, facts: list[Line]) -> list[int]:
    """A case names its facts by words they contain; a number stays as it is (a fact the
    pack doesn't have)."""
    numbers = []
    for named in case["rests_on"]:
        if isinstance(named, int):
            numbers.append(named)
        else:
            numbers.append(next(n for n, fact in enumerate(facts, 1) if named in fact.text))
    return numbers


def code_verdicts() -> list[tuple[dict, str | None, Posting, str, list[Line]]]:
    """Each case with why the code rule drops it (None: it stays)."""
    verdicts = []
    for posting, company, facts, cases in load_packs():
        for case in cases:
            item = PrepItem(text=case["text"], facts=fact_numbers(case, facts))
            question = case["kind"] in QUESTIONS
            why = why_dropped(item, facts, posting, company, question)
            verdicts.append((case, why, posting, company, facts))
    return verdicts


def score(results: list[tuple[dict, bool]]) -> dict:
    """`results` pairs each case with whether it was dropped."""
    planted = [(case, dropped) for case, dropped in results if case["expect"] == "drop"]
    true = [(case, dropped) for case, dropped in results if case["expect"] == "keep"]
    by_kind: Counter = Counter()
    kinds: Counter = Counter()
    for case, dropped in planted:
        kinds[case["planted"]] += 1
        by_kind[case["planted"]] += dropped
    return {
        "planted": len(planted),
        "dropped": sum(dropped for _, dropped in planted),
        "true": len(true),
        "kept": sum(not dropped for _, dropped in true),
        "missed": [case["text"] for case, dropped in planted if not dropped],
        "lost": [case["text"] for case, dropped in true if dropped],
        "by_kind": {kind: (by_kind[kind], total) for kind, total in kinds.items()},
    }


def report(title: str, result: dict) -> None:
    print(f"\n{title}")
    print(f"Planted errors dropped: {result['dropped']}/{result['planted']}")
    print(f"True ones kept: {result['kept']}/{result['true']}")
    for kind, (dropped, total) in sorted(result["by_kind"].items()):
        print(f"  {kind:32} {dropped}/{total}")
    for text in result["missed"]:
        print(f"  MISSED: {text}")
    for text in result["lost"]:
        print(f"  LOST A TRUE ONE: {text}")


def code_rule_result() -> dict:
    return score([(case, why is not None) for case, why, *_ in code_verdicts()])


def with_ai_check() -> dict:
    """The code rule, then the pack's AI check on what it kept, as a real pack runs."""
    from firmfinds.core.budget import Budget
    from firmfinds.services import language_model

    llm = language_model(Budget(max_llm_calls=20, max_seconds=600))
    results: list[tuple[dict, bool]] = []
    by_pack: dict[int, list] = {}
    for case, why, posting, company, facts in code_verdicts():
        if why is not None:
            results.append((case, True))
        else:
            by_pack.setdefault(id(facts), []).append((case, posting, company, facts))
    for group in by_pack.values():
        _, posting, company, facts = group[0]
        items = [PrepItem(text=case["text"], facts=fact_numbers(case, facts)) for case, *_ in group]
        step = StepRecord(name=CHECK_TALK.name, started_at="", input="")
        unsupported = checked_talk(items, facts, posting, company, llm, step)
        if step.error:
            print(f"check failed: {step.error}")
        results += [(case, index in unsupported) for index, (case, *_) in enumerate(group)]
    return score(results)


def main() -> int:
    report("Code rule alone (no AI)", code_rule_result())
    if "check" in sys.argv[1:]:
        report("Code rule, then the AI check", with_ai_check())
    return 0


if __name__ == "__main__":
    sys.exit(main())
