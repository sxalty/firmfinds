"""How the prep sheet's rules do on postings from fields they weren't written from.

    uv run python -m evals.heldout          the code rules: free, no AI (also run by pytest)
    uv run python -m evals.heldout live     also the AI, with Lumen: the posting reader's
                                            level, where it finds the fine print and the
                                            deadline, and the leader picked for the job's
                                            area

The set (evals/heldout_postings.json) covers banking, consulting, accounting, insurance,
nursing, government, a university, retail, manufacturing, biotech, hospitality, a
nonprofit, law, news, HR, IT, logistics, defense, admissions, mortgage lending, a bakery,
background investigations, and one tech internship as a control.
Rules are never written from its postings' words: a failure is fixed by a rule about a
kind of input that holds for all of them. Add postings from new fields before tuning more.
"""

import json
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from firmfinds.core.run_log import StepRecord
from firmfinds.core.steps import READ_POSTING
from firmfinds.prep.pack import (
    MAX_LIKELY,
    Line,
    PrepItem,
    Talk,
    job_lines,
    kept_items,
)
from firmfinds.prep.posting import Posting, PostingFields, filled_by_ai, name_from_slug

CASES = Path(__file__).parent / "heldout_postings.json"


def load() -> dict:
    return json.loads(CASES.read_text())


def posting_of(case: dict) -> Posting:
    fields = case["posting"]
    return Posting(**fields | {"skills": tuple(fields["skills"]), "read_from": "the pasted text"})


def kept_questions(case: dict, posting: Posting, texts: list[str], kind: str) -> list[str]:
    """The questions of this kind a sheet keeps, by the same rules a real sheet uses."""
    facts = job_lines(posting)
    items = [PrepItem(text=text) for text in texts]
    about_you = kind == "likely"
    kept = kept_items(
        items,
        facts,
        posting,
        posting.company,
        True,
        Talk(),
        MAX_LIKELY if about_you else 4,
        MAX_LIKELY // 2 if about_you else 1,
        asked_of_you=about_you,
    )
    return [line.text for line in kept]


def posting_checks(case: dict) -> Iterator[tuple[str, bool, str]]:
    """(what was checked, whether it came out as a person expects, what it gave)."""
    posting = posting_of(case)
    shown = {line.text for line in job_lines(posting)}
    for line in case["kept"]:
        yield f"keeps “{line}”", line in shown, ""
    for line in case["dropped"]:
        yield f"drops “{line}”", line not in shown, ""

    kept = kept_questions(case, posting, case["your_questions"], "likely")
    for text in case["your_questions"]:
        yield f"keeps question “{text}”", text in kept, ""
    for invented in case["invented"]:
        kept = kept_questions(case, posting, [invented["text"]], invented["kind"])
        yield f"drops invented “{invented['text']}”", not kept, ""


class Answers:
    """Stands in for the posting reader's AI: answers with the given employer's name."""

    def __init__(self, company: str) -> None:
        self.company = company

    def structured(self, schema, system, user, step):
        return PostingFields(company=self.company)


def name_checks(case: dict) -> Iterator[tuple[str, bool, str]]:
    posting = Posting(
        company=name_from_slug(case["code"]), read_from=case["board"], text=case["text"]
    )
    step = StepRecord(name=READ_POSTING.name)
    company = filled_by_ai(posting, Answers(case["stated"]), step).company  # type: ignore[arg-type]
    label = f"{case['board']} code “{case['code']}” with “{case['stated']}”"
    yield label, company == case["expect"], company


def all_checks() -> Iterator[tuple[str, str, bool, str]]:
    """(case, check, ok, what it gave) for every offline check in the set."""
    cases = load()
    for case in cases["postings"]:
        for check, ok, gave in posting_checks(case):
            yield case["id"], check, ok, gave
    for case in cases["link_names"]:
        for check, ok, gave in name_checks(case):
            yield "company name", check, ok, gave
    for case in cases["teams"]:
        shown = Posting(team=case["team"]).team
        yield "team name", f"“{case['team']}”", shown == case["shown"], shown


def live_checks() -> Iterator[tuple[str, str, bool, str]]:
    """The AI on each posting, pasted as a visitor would paste it: the reader's level, the
    job lines a sheet keeps once it has quoted where the fine print starts, and the leader
    picked for the job's area. Then each deadline wording on one posting: the date the
    sheet shows, none for a posted, start, end or reply date."""
    from firmfinds.core.budget import Budget
    from firmfinds.core.run_log import RunLog
    from firmfinds.prep.pack import level_of, pick_leader
    from firmfinds.prep.posting import read_posting
    from firmfinds.services import language_model

    llm = language_model(Budget(max_llm_calls=120, max_seconds=1800))
    for case in load()["postings"]:
        fields = case["posting"]
        pasted = f"{fields['role']}\n{fields['team']}\n{fields['text']}"
        step = StepRecord(name=READ_POSTING.name)
        posting = read_posting(link="", text=pasted, llm=llm, step=step)
        level = level_of(replace(posting, role=posting.role or fields["role"]))
        expected = " or ".join(case["level"])
        yield case["id"], "level", level in case["level"], f"{level} (expected {expected})"
        shown = {line.text for line in job_lines(posting)}
        for line in case["kept"]:
            yield case["id"], f"keeps “{line}”", line in shown, ""
        for line in case["dropped"]:
            yield case["id"], f"drops “{line}”", line not in shown, ""
        people = [Line(text, (1,)) for text in case["people"]]
        leader = pick_leader(people, posting_of(case), llm, RunLog())
        name = leader.text.split(",")[0] if leader else ""
        expected = case["leader"]
        ok = name in expected if expected else not leader
        gave = name or "no leader, so the CEO alone"
        yield case["id"], "leader", ok, f"{gave} (expected {' or '.join(expected or ['none'])})"
    cases = load()
    for case in cases["deadlines"]:
        pasted = f"{cases['deadline_posting']}\n{case['text']}"
        posting = read_posting(
            link="", text=pasted, llm=llm, step=StepRecord(name=READ_POSTING.name)
        )
        gave = posting.deadline or "none"
        yield "deadline", f"“{case['text']}”", posting.deadline == case["expect"], gave


def main() -> int:
    failed = [(case, check, gave) for case, check, ok, gave in all_checks() if not ok]
    total = sum(1 for _ in all_checks())
    print(f"Code rules: {total - len(failed)} of {total} as expected")
    for case, check, gave in failed:
        print(f"  ✗ {case}: {check}" + (f" → {gave}" if gave else ""))
    if "live" in sys.argv[1:]:
        checks = list(live_checks())
        right = sum(ok for _, _, ok, _ in checks)
        print(f"\nWith the AI reading each posting: {right} of {len(checks)} as expected")
        for case, check, ok, gave in checks:
            if not ok or check in ("level", "leader") or case == "deadline":
                print(f"  {'✓' if ok else '✗'} {case}: {check}" + (f" → {gave}" if gave else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
