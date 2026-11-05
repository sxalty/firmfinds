"""Compare AI models as the analysts, against the agreed criteria (2026-11-04).

    uv run python -m evals.analyst_models          # round 1: all candidates, 12 briefs
    uv run python -m evals.analyst_models round2   # round 2: beam-1.0 on new companies

Runs real briefs (Lumen and Tavily) with only the analysts' model changed. Every model
gets the same search results, kept in runs/analyst_models[_round2]_searches.json, so a
difference comes from the model and each company's planned searches are paid for once.
Results go to runs/analyst_models[_round2].json after every brief, so a stopped run picks
up where it left off; delete both files to start over. Round 1 costs about 50 Tavily
credits, round 2 about 36.

Code measures facts, claims removed and time. Whether the CEO, latest revenue and main
product are right is read against the sources afterwards, from each brief's saved log.
Token cost is only reported ("not a problem rn").
"""

import json
import re
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

from firmfinds.ai.lumen import DEFAULT_MODELS, LumenLLM, model_lists
from firmfinds.core.budget import Budget
from firmfinds.core.models import ResearchState
from firmfinds.core.run_log import RunLog
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.research.fact_check import REMOVE
from firmfinds.research.graph import run_research, save_research_run
from firmfinds.services import Services, read_api_key, real_services

BASELINE = "qwen3.8-flash"
CANDIDATES = ("qwen3.6-35b-a3b", "qwen3.8-27b", "beam-1.0")
COMPANIES = (
    ("Notion", "https://www.notion.com"),
    ("Zalo", "https://zalo.me"),
    ("Datadog", "https://www.datadoghq.com"),
)
ROUND_2_COMPANIES = (
    ("Canva", "https://www.canva.com"),
    ("Nubank", "https://nubank.com.br"),
    ("Sinch", "https://sinch.com"),
)
MAX_SECONDS = 120  # Tighter than the app's 150-second limit


class FileSearches(SharedSearches):
    """Search results in one file, so every model reads the same ones."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.saved: dict[str, dict] = json.loads(path.read_text()) if path.exists() else {}

    def get(self, key: str, max_seconds: float) -> dict | None:
        return self.saved.get(key)

    def save(self, key: str, response: dict) -> None:
        with self.lock:
            self.saved[key] = response
            self.path.write_text(json.dumps(self.saved))


def fact_check_counts(steps: list[dict]) -> tuple[int, int]:
    """(claims checked, claims the fact-checker removed) from a run's log."""
    step = next((s for s in steps if s["name"].startswith("9 fact_check")), None)
    if step is None:
        return 0, 0
    verdicts = re.findall(r'"verdict"\s*:\s*"(\w+)"', step.get("output") or "")
    return len(verdicts), sum(verdict in REMOVE for verdict in verdicts)


def run_row(
    company: str, model: str, state: ResearchState, log: dict, seconds: float, path: Path
) -> dict:
    """What one brief measured."""
    steps = log["steps"]
    analysts = [s for s in steps if s["name"].startswith("6 analyst")]
    claims, removed = fact_check_counts(steps)
    return {
        "company": company,
        "model": model,
        "seconds": round(seconds, 1),
        "slowest_analyst_seconds": max((s["seconds"] for s in analysts), default=0),
        "facts": sum(len(findings.facts) for findings in state.get("findings", [])),
        "claims": claims,
        "removed": removed,
        "tokens": log["totals"]["ai_tokens"],
        "credits": log["totals"]["tavily_credits"],
        # A backup answered, so this brief doesn't measure the model being tested.
        "fell_back": any(s.get("model") != model for s in analysts),
        "errors": [s["name"] for s in steps if s.get("error")] + list(state.get("errors", [])),
        "log": str(path),
    }


def model_summary(rows: list[dict]) -> dict:
    """One model's results over its briefs."""
    claims = sum(row["claims"] for row in rows)
    return {
        "briefs": len(rows),
        "average_facts": sum(row["facts"] for row in rows) / len(rows),
        "average_claims": claims / len(rows),
        "removed_share": sum(row["removed"] for row in rows) / claims if claims else 0.0,
        "slowest_seconds": max(row["seconds"] for row in rows),
        "average_tokens": sum(row["tokens"] for row in rows) / len(rows),
        "fell_back": sum(row["fell_back"] for row in rows),
    }


def failed_criteria(candidate: dict, baseline: dict) -> list[str]:
    """Which measured criteria a candidate misses. The accuracy of the CEO, revenue and
    product is read by hand, and is needed on top of an empty list here."""
    failed = []
    if candidate["average_facts"] < baseline["average_facts"]:
        failed.append("fewer facts")
    if candidate["removed_share"] >= baseline["removed_share"]:
        failed.append("removed share not lower")
    if candidate["slowest_seconds"] >= MAX_SECONDS:
        failed.append(f"a brief took {MAX_SECONDS} s or more")
    if candidate["fell_back"]:
        failed.append("a backup model answered")
    return failed


def research_with(company: str, website: str, model: str, searches: FileSearches) -> dict:
    budget = Budget()
    log = RunLog(f"{company} analyst {model}", echo=lambda _: None)
    services: Services = real_services(log.label, budget, log, shared_searches=searches)
    backups = tuple(name for name in DEFAULT_MODELS["fast"] if name != model)
    models = {**model_lists(), "fast": (model, *backups)}
    services = replace(services, llm=LumenLLM(read_api_key("LUMEN_API_KEY"), budget, models=models))
    started = time.monotonic()
    state = run_research(company, website, services)
    seconds = time.monotonic() - started
    path = save_research_run(state, services)
    return run_row(company, model, state, log.as_dict(budget), seconds, path)


def print_comparison(rows: list[dict], candidates: tuple[str, ...]) -> None:
    print(
        f"\n{'model':<18}{'briefs':>7}{'facts':>7}{'claims':>8}{'removed':>9}"
        f"{'slowest':>9}{'tokens':>9}"
    )
    summaries = {
        model: model_summary(mine)
        for model in (BASELINE, *candidates)
        if (mine := [row for row in rows if row["model"] == model])
    }
    for model, summary in summaries.items():
        print(
            f"{model:<18}{summary['briefs']:>7}{summary['average_facts']:>7.1f}{summary['average_claims']:>8.1f}"
            f"{summary['removed_share']:>9.1%}{summary['slowest_seconds']:>8.0f}s"
            f"{summary['average_tokens']:>9.0f}"
        )
    if BASELINE not in summaries:
        return
    for model, summary in summaries.items():
        if model != BASELINE:
            problems = failed_criteria(summary, summaries[BASELINE])
            print(f"{model}: {'; '.join(problems) or 'passes what code measures'}")


def turn_order(models: tuple[str, ...], company_number: int) -> tuple[str, ...]:
    """Models take turns going first: the first pays for live searches, which is slower."""
    start = company_number % len(models)
    return models[start:] + models[:start]


def main() -> int:
    second_round = sys.argv[1:] == ["round2"]
    companies = ROUND_2_COMPANIES if second_round else COMPANIES
    candidates = ("beam-1.0",) if second_round else CANDIDATES
    suffix = "_round2" if second_round else ""
    results = Path(f"runs/analyst_models{suffix}.json")
    results.parent.mkdir(exist_ok=True)
    rows: list[dict] = json.loads(results.read_text()) if results.exists() else []
    done = {(row["company"], row["model"]) for row in rows}
    searches = FileSearches(Path(f"runs/analyst_models{suffix}_searches.json"))
    # Company by company, so a slow hour on Lumen doesn't fall on one model only.
    for number, (company, website) in enumerate(companies):
        for model in turn_order((BASELINE, *candidates), number):
            if (company, model) in done:
                continue
            print(f"{company} with {model}…", flush=True)
            row = research_with(company, website, model, searches)
            rows.append(row)
            results.write_text(json.dumps(rows, indent=2))
            print(
                f"  {row['seconds']:.0f} s, {row['facts']} facts, "
                f"{row['removed']}/{row['claims']} removed, {row['credits']:g} credits"
                f"{', FELL BACK' if row['fell_back'] else ''}"
                f"{', errors: ' + str(row['errors']) if row['errors'] else ''}",
                flush=True,
            )
    print_comparison(rows, candidates)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
