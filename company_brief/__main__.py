"""Terminal entry point.

uv run python -m company_brief research "Datadog" datadoghq.com
uv run python -m company_brief discover --industry "B2B SaaS" --location Minneapolis --size 100-200
uv run python -m company_brief serve      (the web page, at http://127.0.0.1:8000)
"""

import argparse
import sys
from pathlib import Path

from company_brief.discovery import (
    clean_criteria,
    describe_criteria,
    run_discovery,
    save_discovery_run,
)
from company_brief.research import InvalidInput, brief_problem, run_research, save_research_run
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
    log_path = save_research_run(state, services)
    if problem := brief_problem(state):
        print(problem, file=sys.stderr)
        return 1
    print_result(state["markdown"], services, log_path)
    if review := state.get("review"):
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
    print_result(state["markdown"], services, save_discovery_run(state, services))
    return 0


def serve_command(args: argparse.Namespace) -> int:
    import uvicorn

    print(f"Open http://127.0.0.1:{args.port} in your browser. Press Ctrl+C to stop.")
    uvicorn.run("company_brief.web:app", host="127.0.0.1", port=args.port, log_level="warning")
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
    serve = commands.add_parser("serve", help="Run the web page on this computer.")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(handler=serve_command)
    args = parser.parse_args()
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
