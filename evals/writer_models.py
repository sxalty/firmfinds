"""Compare AI models as the brief's writer, on the same real facts.

    uv run python -m evals.writer_models [rounds] [model ...]

Each model writes from the facts the analysts found in saved runs, then its brief goes
through the real code checks and the real fact-checker. Lower removals mean its claims
stray less from the facts. Lumen coins only: no searches, no Tavily credits. Results are
saved to runs/writer_models.json after every run, and finished runs aren't repeated.
"""

import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from statistics import mean
from types import SimpleNamespace

from dotenv import load_dotenv

from evals.replay_checks import saved_briefs
from firmfinds.ai.lumen import DEFAULT_MODELS, LumenLLM
from firmfinds.core.budget import Budget
from firmfinds.core.models import AnalystFindings, Source
from firmfinds.core.run_log import RunLog
from firmfinds.research import graph
from firmfinds.services import read_api_key

# The analyst test's qwen3.8-flash runs: private, public, and non-English companies.
COMPANIES = {
    "notion": "https://notion.so",
    "zalo": "https://zalo.me",
    "canva": "https://canva.com",
    "nubank": "https://nubank.com.br",
    "sinch": "https://sinch.com",
    "datadog": "https://datadoghq.com",
}
MODELS = (
    "qwen3.6-35b-a3b",
    "qwen3.8-27b",
    "qwen3.8-flash",
    "beam-1.0",
    "muse-glimmer-30b",
    "deepseek-v4-flash",
)
FACT_SECTIONS = ("tldr", "financials", "developments", "deals", "people")
RESULTS = Path("runs/writer_models.json")
PARALLEL_RUNS = 4


def saved_inputs() -> dict[str, tuple[list, list[Source]]]:
    """Each company's latest run from the analyst test: its facts and sources."""
    found = {}
    for name, _, facts, sources in saved_briefs():
        for company in COMPANIES:
            if f"_{company}-analyst-qwen3-8-flash" in name:
                found[company] = (facts, sources)
    return found


def one_run(key: str, model: str, company: str, facts: list, sources: list[Source]) -> dict:
    budget = Budget()
    models = {**DEFAULT_MODELS, "careful": (model,)}
    services = SimpleNamespace(
        llm=LumenLLM(key, budget, models=models),
        budget=budget,
        log=RunLog(f"{company} writer {model}", echo=lambda _: None),
    )
    runtime = SimpleNamespace(context=services)
    state = {
        "company": company,
        "website": COMPANIES[company],
        "findings": [AnalystFindings(facts=facts)],
        "sources": sources,
        "extra_sources": [],
    }
    started = time.monotonic()
    written = graph.write_brief(state, runtime)
    seconds = time.monotonic() - started
    row = {"model": model, "company": company, "seconds": round(seconds, 1)}
    if written.get("errors"):
        return row | {"failed": str(written["errors"])[:200]}
    checked = graph.check({**state, "brief": written["brief"]}, runtime)
    claims = sum(len(getattr(checked["brief"], s)) for s in FACT_SECTIONS)
    final = graph.fact_check({**state, **checked}, runtime)
    writer_step = next(s for s in services.log.steps if s.name == "7 write_brief")
    removed = final.get("removed_claims", checked["removed_claims"])
    return row | {
        "tokens": writer_step.tokens,
        "written": sum(len(getattr(written["brief"], s)) for s in FACT_SECTIONS),
        "code_removed": len(checked["removed_claims"]),
        "all_removed": len(removed),
        "kept": sum(len(getattr(final.get("brief", checked["brief"]), s)) for s in FACT_SECTIONS),
        "claims_checked": claims,
        "brief": final.get("brief", checked["brief"]).model_dump(),
    }


def summary(rows: list[dict]) -> None:
    columns = ("runs", "failed", "kept", "code", "all", "sec", "tokens")
    print(f"{'model':22} " + " ".join(f"{column:>7}" for column in columns))
    for model in sorted({row["model"] for row in rows}):
        mine = [row for row in rows if row["model"] == model]
        fine = [row for row in mine if "failed" not in row]
        if not fine:
            print(f"{model:22} {len(mine):4} {len(mine):6}")
            continue
        print(
            f"{model:22} {len(mine):4} {len(mine) - len(fine):6} "
            f"{mean(r['kept'] for r in fine):6.1f} {mean(r['code_removed'] for r in fine):6.1f} "
            f"{mean(r['all_removed'] for r in fine):6.1f} {mean(r['seconds'] for r in fine):6.1f} "
            f"{mean(r['tokens'] for r in fine):8.0f}"
        )


def main() -> int:
    load_dotenv()
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    models = sys.argv[2:] or MODELS
    key = read_api_key("LUMEN_API_KEY")
    inputs = saved_inputs()
    print(f"companies: {sorted(inputs)}")
    jobs = [
        (key, model, company, *inputs[company])
        for _ in range(rounds)
        for model in models
        for company in inputs
    ]

    def attempt(job: tuple) -> dict:
        try:
            return one_run(*job)
        except Exception as error:
            return {"model": job[1], "company": job[2], "seconds": 0, "failed": repr(error)[:200]}

    rows = json.loads(RESULTS.read_text()) if RESULTS.exists() else []
    finished = Counter((row["model"], row["company"]) for row in rows)
    remaining = []
    for job in jobs:
        if finished[job[1], job[2]] > 0:
            finished[job[1], job[2]] -= 1
        else:
            remaining.append(job)
    with ThreadPoolExecutor(PARALLEL_RUNS) as pool:
        for future in as_completed(pool.submit(attempt, job) for job in remaining):
            row = future.result()
            rows.append(row)
            RESULTS.write_text(json.dumps(rows, indent=1))
            print(f"{row['model']} {row['company']}: {row.get('failed', 'ok')}", flush=True)
    summary(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
