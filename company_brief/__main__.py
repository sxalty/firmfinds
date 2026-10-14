"""Terminal entry point.

uv run python -m company_brief research "Datadog" datadoghq.com
uv run python -m company_brief discover --industry "B2B SaaS" --location Minneapolis --size 100-200
"""

import argparse
import json
import sys
from pathlib import Path

from company_brief.discovery import clean_criteria, describe_criteria, run_discovery
from company_brief.render import render_review
from company_brief.research import InvalidInput, all_sources, run_research
from company_brief.services import MissingKeyError, Services, discovery_budget, real_services


def print_result(markdown: str, services: Services, log_path: Path) -> None:
    budget = services.budget
    print(f"\n{markdown}")
    print(
        f"Used {budget.credits_used:g} Tavily credits and {budget.llm_calls} Gemini calls "
        f"({budget.tokens} tokens). Log: {log_path}"
    )


def research_command(args: argparse.Namespace) -> int:
    try:
        services = real_services(args.company)
    except MissingKeyError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Researching {args.company} ({args.website})…")
    try:
        state = run_research(args.company, args.website, services)
    except InvalidInput as error:
        print(error, file=sys.stderr)
        return 1

    sources = [source.model_dump() for source in all_sources(state)]
    files = {"brief.md": state["markdown"], "sources.json": json.dumps(sources, indent=2)}
    review = state.get("review")
    if review:
        review_step = next(s for s in services.log.steps if s.name == "11 expert_review")
        checks = [turn for turn in review_step.trace if "observation" in turn]
        files["review.md"] = render_review(state["company"], review, checks)
    log_path = services.log.save(services.budget, files)
    print_result(state["markdown"], services, log_path)
    if review:
        review_path = log_path.with_name(f"{log_path.stem}_review.md")
        print(f"Internal review: {len(review.recommendations)} recommendations → {review_path}")
    return 0


def discover_command(args: argparse.Namespace) -> int:
    try:
        criteria = clean_criteria(args.industry, args.location, args.size)
        services = real_services(f"discover {args.industry} {args.location}", discovery_budget())
    except (InvalidInput, MissingKeyError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Finding companies: {describe_criteria(criteria)}…")
    state = run_discovery(criteria, services)
    log_path = services.log.save(services.budget, {"discovery.md": state["markdown"]})
    print_result(state["markdown"], services, log_path)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="company_brief", description=__doc__)
    commands = parser.add_subparsers(required=True)
    research = commands.add_parser("research", help="Write a cited brief about one company.")
    research.add_argument("company", help="Company name, e.g. Datadog")
    research.add_argument("website", help="Company website, e.g. datadoghq.com")
    research.set_defaults(handler=research_command)
    discover = commands.add_parser("discover", help="Find companies that match criteria.")
    discover.add_argument("--industry", required=True, help='e.g. "B2B SaaS"')
    discover.add_argument("--location", required=True, help='e.g. "Minnesota Twin Cities"')
    discover.add_argument("--size", help="Employee range, e.g. 100-200")
    discover.set_defaults(handler=discover_command)
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
