"""Does choosing passages by each claim's details (research/evidence.py) improve verdicts?

    uv run python -m evals.structured_retrieval [rounds] [max_coins] [model] [new]

With `new` at the end, only today's picker runs, to compare models on the same claims.

Only the passage picker differs: the same model, instructions, claims, and sources. Claims
are what each company's latest saved brief sent to the fact-checker, including those it
then removed, plus planted errors: a true-looking claim with one figure or year changed
to a value not on its sources. Each picker runs `rounds` times, to separate real
differences from the model's own variation. No Tavily; Lumen coins only, and it stops
before `max_coins` (estimated high, as if every token cost the output price).

Results go to runs/structured_retrieval.json; a person reads the claims whose verdict
changed, since fewer removals alone could also mean a more careless checker.
"""

import json
import random
import re
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from dotenv import load_dotenv

from evals.lumen_pressure import connect
from firmfinds.core.chunks import bm25
from firmfinds.core.models import Brief, ClaimChecks, Source
from firmfinds.core.run_log import StepRecord
from firmfinds.research import fact_check
from firmfinds.research.evidence import MAX_PASSAGE_CHARS, passages, sentences
from firmfinds.research.prompts import FACT_CHECK_SYSTEM

RUNS = Path("runs")
RESULTS = RUNS / "structured_retrieval.json"
CALLS_AT_ONCE = 4
# Each model's coins per million output tokens, its highest price.
OUTPUT_PRICES = {"qwen3.6-35b-a3b": 1.138217, "beam-1.0": 1.1, "glm-5.3": 4.248318}
PLANTED_PER_BRIEF = 4
REMOVED = ("not_supported", "contradicted")
RUN_NAME = re.compile(r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_(.+)\.json$")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def old_passages(claim: str, content: str, count: int = 3) -> list[str]:
    """The picker before 2026-11-04: the highest word-match scores."""
    found = sentences(content)
    scored = bm25(claim, found)
    best = sorted(range(len(found)), key=lambda i: -scored[i])[:count]
    picked = sorted(i for i in best if scored[i] > 0)
    return [" ".join(found[max(0, i - 1) : i + 2])[:MAX_PASSAGE_CHARS] for i in picked]


def changed_number(text: str, rng: random.Random, sources_text: str) -> str | None:
    """The claim with one figure or year changed to a value on none of its sources."""
    numbers = list(NUMBER.finditer(text))
    rng.shuffle(numbers)
    for match in numbers:
        old = match.group()
        digits = [i for i, char in enumerate(old) if char.isdigit()]
        position = digits[-1] if re.fullmatch(r"(19|20)\d\d", old) else digits[0]
        new_digit = str((int(old[position]) + rng.randint(2, 7)) % 10)
        new = old[:position] + new_digit + old[position + 1 :]
        if new[0] != "0" and new not in sources_text:
            return text[: match.start()] + new + text[match.end() :]
    return None


def load_briefs(rng: random.Random) -> list[dict]:
    latest: dict[str, Path] = {}
    for path in sorted(RUNS.glob("*.json")):
        if match := RUN_NAME.match(path.name):
            latest[match.group(1)] = path
    briefs = []
    for name, path in sorted(latest.items()):
        sources_path = path.with_name(f"{path.stem}_sources.json")
        if not sources_path.exists():
            continue
        steps = {step["name"]: step for step in json.loads(path.read_text())["steps"]}
        written = steps.get("7 write_brief")
        if not written or not written.get("output") or not steps.get("9 fact_check"):
            continue
        try:
            brief = Brief.model_validate_json(written["output"])
        except ValueError:
            continue
        sources = {}
        for row in json.loads(sources_path.read_text()):
            sources[row["id"]] = Source(
                id=row["id"],
                url=row["url"],
                title=row["title"],
                groups=row.get("groups") or ["overview"],
                content=row.get("content") or "",
                published_date=row.get("published_date"),
            )
        claims = fact_check.claims_to_check(brief)
        if not claims or not any(bullet.source_ids[0] in sources for _, bullet in claims):
            continue
        planted = []
        for section, bullet in rng.sample(claims, len(claims)):
            cited = " ".join(sources[i].content for i in bullet.source_ids if i in sources)
            if len(planted) == PLANTED_PER_BRIEF or not cited:
                continue
            if new_text := changed_number(bullet.text, rng, cited):
                planted.append((section, bullet.model_copy(update={"text": new_text})))
        briefs.append(
            {
                "company": name.replace("-", " ").replace("_", " "),
                "about": brief.tldr[0].text if brief.tldr else "",
                "claims": claims + planted,
                "real": len(claims),
                "sources": sources,
                "before": verdicts_in_log(steps["9 fact_check"], len(claims)),
            }
        )
    return briefs


def verdicts_in_log(step: dict, claims: int) -> dict[int, str]:
    """What the brief's own run decided, when it checked these same claims (code checks may
    have removed some first, which shifts the numbering)."""
    if step.get("input") != f"{claims} claims":
        return {}
    try:
        checks = ClaimChecks.model_validate_json(step["output"]).checks
    except ValueError:
        return {}
    return {check.claim_id: check.verdict for check in checks}


def request(brief: dict, picker) -> str:
    """The fact-checker's real text, with the given picker in place."""
    fact_check.passages = picker
    try:
        evidence = fact_check.evidence_text(brief["claims"], brief["sources"])
    finally:
        fact_check.passages = passages
    return f"The brief is about {brief['company']}: {brief['about']}\n\n{evidence}"


def check_once(llm, spent: dict, max_coins: float, job: tuple) -> dict:
    index, picker, round_number, text = job
    if spent["coins"] >= max_coins:
        return {"brief": index, "picker": picker, "round": round_number, "skipped": True}
    step = StepRecord(name="9 fact_check", started_at="", input="")
    started = time.monotonic()
    try:
        answer = llm.structured(ClaimChecks, FACT_CHECK_SYSTEM, text, step)
        verdicts = {check.claim_id: check.verdict for check in answer.checks}
        error = ""
    except Exception as failure:
        verdicts, error = {}, type(failure).__name__
    spent["tokens"] += step.tokens
    spent["coins"] += step.tokens * spent["price"] / 1_000_000
    spent["seconds"].append(time.monotonic() - started)
    return {
        "brief": index,
        "picker": picker,
        "round": round_number,
        "verdicts": verdicts,
        "error": error,
    }


def majority(values: list[str]) -> str:
    return Counter(values).most_common(1)[0][0] if values else "none"


def summarize(briefs: list[dict], answers: list[dict]) -> dict:
    rows: list[dict] = []
    for index, brief in enumerate(briefs):
        for claim_id, (section, bullet) in enumerate(brief["claims"]):
            row: dict = {
                "company": brief["company"],
                "section": section,
                "text": bullet.text,
                "planted": claim_id >= brief["real"],
                "log_verdict": brief["before"].get(claim_id) if claim_id < brief["real"] else None,
                "old": [],
                "new": [],
            }
            for answer in answers:
                if answer["brief"] == index and answer.get("verdicts"):
                    row[answer["picker"]].append(answer["verdicts"].get(claim_id, "missing"))
            rows.append(row)
    usable = [row for row in rows if row["new"]]
    real = [row for row in usable if not row["planted"]]
    planted = [row for row in usable if row["planted"]]

    def share(group: list[dict], picker: str, verdicts: tuple) -> str:
        total = sum(len(row[picker]) for row in group)
        hit = sum(verdict in verdicts for row in group for verdict in row[picker])
        return f"{hit}/{total} ({hit / total:.1%})" if total else "0/0"

    def unsteady(group: list[dict], picker: str) -> int:
        return sum(len(set(row[picker])) > 1 for row in group)

    flipped = [row for row in real if row["old"] and majority(row["old"]) != majority(row["new"])]
    return {
        "real_claims": len(real),
        "planted_claims": len(planted),
        "real_removed_old": share(real, "old", REMOVED),
        "real_removed_new": share(real, "new", REMOVED),
        "real_partly_old": share(real, "old", ("partly",)),
        "real_partly_new": share(real, "new", ("partly",)),
        "planted_caught_old": share(planted, "old", (*REMOVED, "partly")),
        "planted_caught_new": share(planted, "new", (*REMOVED, "partly")),
        "planted_supported_old": share(planted, "old", ("supported",)),
        "planted_supported_new": share(planted, "new", ("supported",)),
        "claims_unsteady_old": unsteady(real, "old"),
        "claims_unsteady_new": unsteady(real, "new"),
        "claims_changed": len(flipped),
        "rows": rows,
    }


def main() -> None:
    load_dotenv()
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    max_coins = float(sys.argv[2]) if len(sys.argv) > 2 else 9.0
    model = sys.argv[3] if len(sys.argv) > 3 else "qwen3.6-35b-a3b"
    new_only = len(sys.argv) > 4 and sys.argv[4] == "new"
    briefs = load_briefs(random.Random(124))
    print(
        f"{len(briefs)} briefs, {sum(b['real'] for b in briefs)} real claims, "
        f"{sum(len(b['claims']) - b['real'] for b in briefs)} planted",
        flush=True,
    )
    jobs = [
        (index, name, round_number, request(brief, picker))
        for round_number in range(rounds)
        for name, picker in ([] if new_only else [("old", old_passages)]) + [("new", passages)]
        for index, brief in enumerate(briefs)
    ]
    llm = connect(model)
    spent = {"coins": 0.0, "tokens": 0, "price": OUTPUT_PRICES[model], "seconds": []}
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=CALLS_AT_ONCE) as pool:
        answers = list(pool.map(partial(check_once, llm, spent, max_coins), jobs))
    summary = summarize(briefs, answers)
    summary.update(
        model=model,
        rounds=rounds,
        skipped_calls=sum(bool(answer.get("skipped")) for answer in answers),
        failed_calls=sum(bool(answer.get("error")) for answer in answers),
        tokens=spent["tokens"],
        median_call_s=round(statistics.median(spent["seconds"]), 1),
        slowest_call_s=round(max(spent["seconds"]), 1),
        coins_at_most=round(spent["coins"], 2),
        minutes=round((time.monotonic() - started) / 60, 1),
    )
    RESULTS.parent.mkdir(exist_ok=True)
    results = RESULTS if not new_only else RESULTS.with_name(f"structured_retrieval_{model}.json")
    results.write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    main()
