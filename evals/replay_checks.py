"""Before merging a change to the code checks: what would it change in real saved briefs?

    uv run python -m evals.replay_checks [git reference, default main]

Runs the checks (research/checks.py) from your working copy and from the reference on
every saved brief in runs/, and lists each line that one keeps and the other doesn't. Read
those lines: a test passes only on cases someone thought of (2026-11-05: a unit fix passed
every test but would have removed 13 true lines). Free: no AI calls, no Tavily credits.
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

from firmfinds.core.models import AnalystFindings, Brief, Fact, Source
from firmfinds.research import checks as current_checks

CHECKS_PATH = "firmfinds/research/checks.py"
RUNS = Path("runs")
SECTIONS = ("tldr", "financials", "developments", "deals", "growth", "people")


def checks_at(reference: str) -> ModuleType:
    """The checks module as it is at a git reference."""
    code = subprocess.run(
        ["git", "show", f"{reference}:{CHECKS_PATH}"], capture_output=True, text=True, check=True
    ).stdout
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "baseline_checks.py"
        path.write_text(code)
        spec = importlib.util.spec_from_file_location("baseline_checks", path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Couldn't load the checks at {reference}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def saved_briefs(runs: Path = RUNS) -> Iterator[tuple[str, Brief, list[Fact], list[Source]]]:
    """Each saved run with a writer's answer, its analysts' facts, and its sources. Older
    logs in another shape are skipped; each caller says how many it read."""
    for log_path in sorted(runs.glob("20*.json")):
        sources_path = log_path.with_name(f"{log_path.stem}_sources.json")
        if log_path.stem.endswith("_sources") or not sources_path.exists():
            continue
        try:
            steps = json.loads(log_path.read_text())["steps"]
            writer = next(step for step in steps if step["name"].startswith("7 write"))
            facts = [
                fact
                for step in steps
                if step["name"].startswith("6 analyst")
                for fact in AnalystFindings.model_validate_json(step["output"]).facts
            ]
            saved = json.loads(sources_path.read_text())
            sources = [
                Source.model_validate(source)
                for source in (saved if isinstance(saved, list) else saved["sources"])
            ]
            yield log_path.stem, Brief.model_validate_json(writer["output"]), facts, sources
        except (KeyError, StopIteration, TypeError, ValueError):
            continue


def lines_of(brief: Brief) -> set[str]:
    """Every line of a checked brief, with its section."""
    lines = {f"{section}: {b.text}" for section in SECTIONS for b in getattr(brief, section)}
    if brief.financial_summary:
        lines.add(f"summary: {brief.financial_summary}")
    return lines


def differences(before: set[str], after: set[str]) -> tuple[list[str], list[str]]:
    """(lines only the old checks keep, lines only the new checks keep)."""
    return sorted(before - after), sorted(after - before)


def main() -> int:
    reference = sys.argv[1] if len(sys.argv) > 1 else "main"
    baseline = checks_at(reference)
    read = 0
    gone_total = added_total = 0
    for name, brief, facts, sources in saved_briefs():
        read += 1
        before, _ = baseline.check_brief(brief, facts, sources)
        after, _ = current_checks.check_brief(brief, facts, sources)
        gone, added = differences(lines_of(before), lines_of(after))
        gone_total += len(gone)
        added_total += len(added)
        for line in gone:
            print(f"- {name}: {line}")
        for line in added:
            print(f"+ {name}: {line}")
    print(
        f"\n{read} saved briefs compared with {reference}: {gone_total} lines no longer "
        f"kept (-), {added_total} newly kept (+)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
