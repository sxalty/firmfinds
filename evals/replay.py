"""Re-run the last steps of saved briefs with today's rules, to catch regressions.

    uv run python -m evals.replay [max_companies]

For the latest saved run of each company in runs/, takes the analysts' facts and the
sources from that run and re-runs writer → code checks → fact-checker → formatting with
the real AI model (2 calls per company, no Tavily credits). Then flags anything a
reader would find wrong: typed source numbers, numeric dates, a thin TL;DR, people
without a proper title, undated items, and removed claims.
"""

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

from firmfinds.core.budget import Budget
from firmfinds.core.models import AnalystFindings, Source
from firmfinds.core.run_log import RunLog
from firmfinds.research.graph import check, fact_check, finalize, write_brief
from firmfinds.services import real_services

RUNS = Path("runs")
SECTIONS = ("tldr", "financials", "developments", "deals", "people")
TYPED_CITATION = re.compile(r"\[\d+(?:,\s*\d+)*\]")
NUMERIC_DATE = re.compile(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{2,4}")
YEAR = re.compile(r"\b(?:19|20)\d\d\b")


def latest_runs() -> dict[str, Path]:
    """Company name -> its latest research run log that has analyst results."""
    found: dict[str, Path] = {}
    for log in sorted(RUNS.glob("*.json")):
        if log.name.endswith("_sources.json") or "discover" in log.name:
            continue
        brief = log.with_name(f"{log.stem}_brief.md")
        if brief.exists() and log.with_name(f"{log.stem}_sources.json").exists():
            company = brief.read_text().splitlines()[0].removeprefix("# ").strip()
            found[company] = log  # sorted by time, so the latest wins
    return found


def saved_state(log: Path) -> dict | None:
    data = json.loads(log.read_text())
    findings = [
        AnalystFindings.model_validate_json(step["output"])
        for step in data["steps"]
        if step["name"].startswith("6 analyst") and (step.get("output") or "").startswith("{")
    ]
    profile = next((s for s in data["steps"] if s["name"] == "1 fetch_profile"), None)
    if not findings or not profile:
        return None
    website = json.loads(profile["input"])[0] if profile["input"].startswith("[") else ""
    sources = json.loads(log.with_name(f"{log.stem}_sources.json").read_text())
    company = log.with_name(f"{log.stem}_brief.md").read_text().splitlines()[0][2:].strip()
    return {
        "company": company,
        "website": website.rstrip("/"),
        "findings": findings,
        "sources": [Source(**source) for source in sources],
        "errors": [],
    }


def problems(state: dict) -> list[str]:
    brief = state["brief"]
    found = []
    for section in SECTIONS:
        for bullet in getattr(brief, section):
            if TYPED_CITATION.search(bullet.text):
                found.append(f"{section}: source number typed in the text: {bullet.text[:70]}")
            if section in ("developments", "deals"):
                if NUMERIC_DATE.match(bullet.text):
                    found.append(f"{section}: numeric date: {bullet.text[:70]}")
                if not YEAR.search(bullet.text):
                    found.append(f"{section}: no year: {bullet.text[:70]}")
    if len(brief.tldr) < 3:
        found.append(f"tldr: only {len(brief.tldr)} bullet(s)")
    for bullet in brief.people:
        title = bullet.text.partition(",")[2].strip()
        shouting = title.isupper() and len(title) > 4  # "CEO" is fine, "CHIEF OFFICER" isn't
        if not title or shouting or title.islower() or "not found" in title:
            found.append(f"people: odd title: {bullet.text[:70]}")
    return found


def main() -> int:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    runs = list(latest_runs().items())[-limit:]
    totals = {"companies": 0, "problems": 0, "removed": 0, "ai_calls": 0}
    for company, log in runs:
        state = saved_state(log)
        if state is None:
            continue
        services = real_services(
            f"replay {company}", Budget(max_credits=0), RunLog("replay", echo=lambda _: None)
        )
        runtime = SimpleNamespace(context=services)
        try:
            for node in (write_brief, check, fact_check, finalize):
                state |= node(state, runtime)
        except Exception as error:
            print(f"\n{company}: failed ({str(error)[:80]})")
            continue
        if any(e.startswith("Couldn't write") for e in state.get("errors", [])):
            print(f"\n{company}: the writer failed (AI busy?); skipped")
            continue
        found = problems(state)
        removed = state.get("removed_claims", [])
        totals["companies"] += 1
        totals["problems"] += len(found)
        totals["removed"] += len(removed)
        totals["ai_calls"] += services.budget.llm_calls
        brief = state["brief"]
        counts = ", ".join(f"{s} {len(getattr(brief, s))}" for s in SECTIONS)
        print(f"\n{company} ({log.name[:19]}): {counts}; removed {len(removed)}")
        for line in found + [f"removed: {r[:110]}" for r in removed]:
            print(f"    {line}")
    print(
        f"\n{totals['companies']} companies replayed, {totals['problems']} problems flagged, "
        f"{totals['removed']} claims removed, {totals['ai_calls']} AI calls, 0 Tavily credits."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
