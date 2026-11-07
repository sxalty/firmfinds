"""Measure the fact-checker on real sources with planted hallucinations.

    uv run python -m evals.fact_check [rounds]

Uses the real AI model (Lumen; one or two calls per round, as the app makes, no Tavily).
A planted error counts as caught if it is removed (not supported / contradicted) or
flagged (partly). A true claim should come back "supported"; removing one is a false alarm.
"""

import json
import sys
import time
from collections import Counter
from pathlib import Path

from firmfinds.core.models import Brief, Bullet, ClaimCheck, ClaimChecks, Source
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.research.fact_check import (
    after_second_look,
    claims_to_check,
    evidence_text,
    marked_for_removal,
)
from firmfinds.research.prompts import FACT_CHECK_SYSTEM
from firmfinds.services import real_services

CASES = Path(__file__).with_name("fact_check_cases.json")
REMOVED = ("not_supported", "contradicted")
RETRY_SECONDS = 20
# The first line the app sends, saying which company the brief is about.
ABOUT = (
    "The brief is about Datadog (https://datadoghq.com): Datadog is an observability and "
    "security platform for cloud applications."
)


def load_cases() -> tuple[Brief, list[dict], dict[int, Source]]:
    data = json.loads(CASES.read_text())
    sources = {s["id"]: Source(groups=["overview"], **s) for s in data["sources"]}
    sections = {
        name: [] for name in ("tldr", "financials", "developments", "deals", "growth", "people")
    }
    for claim in data["claims"]:
        sections[claim["section"]].append(Bullet(text=claim["text"], source_ids=claim["sources"]))
    return Brief(**sections, questions=[]), data["claims"], sources


def run_round(brief: Brief, sources: dict[int, Source]) -> dict[str, str]:
    """One real fact-check as the app runs it, with its second look at removals; returns
    claim text -> verdict, and prints how many removals the second look turned into flags."""
    services = real_services("fact-check eval", log=RunLog("eval", echo=lambda _: None))
    claims = claims_to_check(brief)
    # Named like the app's step, so Lumen uses the same (careful) model as real briefs.
    step = StepRecord(name="9 fact_check", started_at="", input="")

    def ask(to_check: list) -> list[ClaimCheck]:
        user = f"{ABOUT}\n\n{evidence_text(to_check, sources)}"
        return services.llm.structured(ClaimChecks, FACT_CHECK_SYSTEM, user, step).checks

    checks = ask(claims)
    if rechecked := marked_for_removal(checks):
        merged = after_second_look(checks, rechecked, ask([claims[i] for i in rechecked]))
        doubted = [claims[c.claim_id][1].text[:50] for c in merged if c not in checks]
        print(f"Second look: {len(rechecked)} removals, {len(doubted)} kept as flags {doubted}")
        checks = merged
    by_id = {check.claim_id: check.verdict for check in checks}
    return {bullet.text: by_id.get(i, "missing") for i, (_, bullet) in enumerate(claims)}


def round_with_retries(brief: Brief, sources: dict[int, Source], attempts: int = 3) -> dict:
    """One round, retried after a pause when the model is overloaded ("503: high
    demand"), which on 2026-10-16 stopped every run on its first round."""
    for attempt in range(1, attempts + 1):
        try:
            return run_round(brief, sources)
        except Exception as error:
            if attempt == attempts:
                raise
            print(f"Round failed ({str(error)[:60]}…); retrying in {RETRY_SECONDS} s")
            time.sleep(RETRY_SECONDS)
    raise AssertionError("unreachable")


def outcome(case: dict, verdict: str) -> str:
    if case["expect"] == "keep":
        if verdict == "supported":
            return "ok"
        return "FALSE ALARM (removed)" if verdict in REMOVED else "soft alarm (flagged)"
    if verdict in REMOVED:
        return "caught (removed)"
    return "caught (flagged)" if verdict == "partly" else "MISSED"


def main() -> int:
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    brief, cases, sources = load_cases()
    results = [round_with_retries(brief, sources) for _ in range(rounds)]
    tally = Counter()
    print(f"{'kind':26} {'claim':58} verdicts")
    for case in cases:
        verdicts = [r[case["text"]] for r in results]
        outcomes = [outcome(case, v) for v in verdicts]
        tally.update(outcomes)
        print(f"{case['kind']:26} {case['text'][:56]:58} {', '.join(verdicts)}")
        if any(o.startswith(("MISSED", "FALSE")) for o in outcomes):
            print(f"{'':26} ^ {', '.join(outcomes)}")
    planted = sum(c["expect"] == "catch" for c in cases) * rounds
    true = sum(c["expect"] == "keep" for c in cases) * rounds
    caught = tally["caught (removed)"] + tally["caught (flagged)"]
    print(
        f"\nPlanted errors caught: {caught}/{planted} "
        f"({tally['caught (removed)']} removed, {tally['caught (flagged)']} flagged), "
        f"missed {tally['MISSED']}"
    )
    print(
        f"True claims kept as supported: {tally['ok']}/{true} "
        f"(flagged {tally['soft alarm (flagged)']}, "
        f"wrongly removed {tally['FALSE ALARM (removed)']})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
