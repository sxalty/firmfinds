"""Load the research runs saved in runs/ into the quality dashboard's table.

    uv run python -m evals.import_runs

Live runs save their own summary; this adds the ones that ran before the dashboard
existed (on this laptop). Only research runs with a brief are loaded, and a run already
in the table is skipped, so running it twice adds nothing. Uses DATABASE_URL from .env.
"""

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from firmfinds.accounts.usage import PostgresStore
from firmfinds.research.run_stats import PostgresRunStats, review_scores, run_summary

RUNS = Path("runs")


def summaries(runs: Path = RUNS) -> list[dict]:
    found = []
    for log_path in sorted(runs.glob("*.json")):
        brief = log_path.with_name(log_path.stem + "_brief.md")
        if log_path.stem.endswith("_sources") or not brief.exists():
            continue
        log = json.loads(log_path.read_text())
        if log.get("label", "").startswith("replay"):
            continue
        review = log_path.with_name(log_path.stem + "_review.md")
        scores = review_scores(review.read_text()) if review.exists() else {}
        found.append(run_summary(log, brief.read_text(), scores))
    return found


def main() -> int:
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        print("DATABASE_URL isn't set in .env: nothing to load into.")
        return 1
    stats = PostgresRunStats(PostgresStore(database_url))
    found = summaries()
    for summary in found:
        stats.add(summary)
    print(f"{len(found)} research runs from {RUNS}/ loaded (ones already there were skipped).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
