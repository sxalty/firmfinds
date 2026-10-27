"""Measure retrieval within a page (RAG part A): does each reader get the right part of
a long page, before (the first 6,000 characters) and after (chunks)?

    uv run python -m evals.retrieval

Each case is a real Datadog page, a claim or topic, and a short "needle" of text the
reader must see. Two readers are measured:

    analyst       what an analyst reads of the page for its topic
    fact-checker  the 3 passages picked for a claim

Pages come from Tavily's 24-hour cache (free); after that, reading them again costs
about 1 credit per 5 pages. No AI calls.
"""

import json
import sys
from pathlib import Path

from firmfinds.core.chunks import focus
from firmfinds.core.models import GROUP_QUESTIONS
from firmfinds.core.pages import MAX_PAGE_CHARS, MAX_SOURCE_CHARS, is_contact_line, readable_text
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.research.evidence import passages
from firmfinds.services import real_services

CASES = Path(__file__).with_name("retrieval_cases.json")


def before(text: str) -> str:
    """What readers saw before RAG: the first 6,000 characters, plus email and phone lines
    from the rest (the old contact rescue)."""
    if len(text) <= MAX_SOURCE_CHARS:
        return text
    rescued = [line for line in text[MAX_SOURCE_CHARS:].splitlines() if is_contact_line(line)]
    return text[:MAX_SOURCE_CHARS] + "\n" + "\n".join(rescued)[:600]


def main() -> int:
    cases = json.loads(CASES.read_text())["cases"]
    services = real_services("retrieval eval", log=RunLog("eval", echo=lambda _: None))
    urls = sorted({case["url"] for case in cases})
    raw = services.search.extract(urls, StepRecord(name="eval", started_at="", input=""))
    pages = {url: readable_text(raw.get(url, ""), MAX_PAGE_CHARS) for url in urls}
    totals = {"analyst before": 0, "analyst after": 0, "checker before": 0, "checker after": 0}
    print(f"{'case':44} {'where':>7}  analyst  fact-checker   (before → after)")
    for case in cases:
        page, needle = pages[case["url"]], case["needle"]
        if needle not in page:
            print(f"{case['name']:44} needle not on the page; skipped")
            continue
        old, new = before(page), page
        results = {
            "analyst before": needle in old,
            "analyst after": needle in focus(new, GROUP_QUESTIONS[case["group"]]),
            "checker before": any(needle in p for p in passages(case["claim"], old, 3)),
            "checker after": any(needle in p for p in passages(case["claim"], new, 3)),
        }
        for key, found in results.items():
            totals[key] += found
        mark = {True: "✓", False: "✗"}
        analyst = f"{mark[results['analyst before']]} → {mark[results['analyst after']]}"
        checker = f"{mark[results['checker before']]} → {mark[results['checker after']]}"
        where = f"{page.index(needle):,}"
        print(f"{case['name']:44} {where:>7}  {analyst:7}  {checker}")
    n = len(cases)
    print(
        f"\nAnalyst saw the fact: {totals['analyst before']}/{n} before, "
        f"{totals['analyst after']}/{n} after."
        f"\nFact-checker's passages held it: {totals['checker before']}/{n} before, "
        f"{totals['checker after']}/{n} after."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
