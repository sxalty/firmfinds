"""The AI's pick of the leader of a job's area, on jobs word lists got wrong.

    uv run python -m evals.leaders          with Lumen: one call a case

Each case is a job and a brief's People lines, with the leaders a person would show
(None: no title leads the job's area, so the sheet shows the CEO with a note). The pick is
kept only when the words it points at are in that title and the job (prep/pack.py,
kept_leader). The postings of evals/heldout_postings.json are checked by `evals.heldout
live`; these are the cases rules about words failed on, and may be tuned on.
"""

import sys
from pathlib import Path

from firmfinds.core.budget import Budget
from firmfinds.core.run_log import RunLog
from firmfinds.prep.pack import Line, pick_leader, read_brief
from firmfinds.prep.posting import Posting

BRIEFS = Path(__file__).parent / "prep_briefs"


def brief_people(name: str) -> list[str]:
    brief = read_brief((BRIEFS / f"{name}.md").read_text())
    return [line.text for line in brief.sections["People to know"]]


AMD = brief_people("amd")
DATADOG = brief_people("datadog")
DISCORD = [
    "Stan Vee, Co-Founder; Chief Technology Officer",
    "Ann King, Director, Business Development",
    "Hu Sak, Chief Executive Officer",
]
SMALL = ["Hu Sak, Chief Executive Officer", "Omar Diaz, General Counsel"]

# (company, role, team, people, the names a person would show first; None: no one but the
# CEO). A Datadog data analyst may sit with engineering or with product.
CASES: list[tuple[str, str, str, list[str], set[str | None]]] = [
    ("AMD", "Account Executive", "Sales", AMD, {"Darren Grasby"}),
    ("AMD", "Marketing Analyst", "", AMD, {"Ariel Kelman"}),
    ("Datadog", "Financial Analyst", "", DATADOG, {"David Obstler"}),
    ("Datadog", "Marketing Analyst", "", DATADOG, {"Sara Varni"}),
    ("Datadog", "Data Analyst", "", DATADOG, {"Alexis Lê-Quôc", "Dr. Yanbing Li", None}),
    (
        "Acme",
        "Account Executive",
        "Enterprise - Account Executives (NA)",
        ["Pat Coe, Co-founder and CEO", "Ann Roe, Chief Revenue Officer"],
        {"Ann Roe"},
    ),
    (
        "Acme",
        "AI Intern",
        "AI",
        ["Jo Roe, Head of Maintenance", "Al Poe, Chief Executive Officer"],
        {None},
    ),
    (
        "Discord",
        "Account Executive, Mobile Gaming",
        "Advertising Solutions",
        DISCORD,
        {"Ann King", None},
    ),
    ("Discord", "Mobile Engineer, Android", "", DISCORD, {"Stan Vee"}),
    (
        "Acme",
        "Software Engineer (Contract)",
        "",
        [*SMALL, "Stan Vee, Chief Technology Officer"],
        {"Stan Vee"},
    ),
    (
        "Goldman Sachs",
        "Summer Analyst",
        "Global Markets",
        ["David Solomon, Chairman and CEO", "Jane Roe, Chief Marketing Officer"],
        {None},
    ),
    (
        "Netflix",
        "Production Assistant",
        "Production",
        [
            "Ted Sarandos, Co-CEO",
            "Eunice Kim, Chief Product Officer",
            "Bela Bajaria, Chief Content Officer",
        ],
        {"Bela Bajaria", None},
    ),
    (
        "JPMorgan Chase",
        "Analyst",
        "Investment Banking",
        ["Jamie Dimon, Chairman and CEO", "Jane Roe, Head of Investor Relations"],
        {None},
    ),
    (
        "General Atlantic",
        "Growth Equity Associate",
        "",
        ["Bill Ford, Chairman and CEO", "Jane Roe, Chief Marketing Officer"],
        {None},
    ),
    (
        "Datadog",
        "Revenue Accountant",
        "",
        [
            "Olivier Pomel, CEO",
            "Sean Walters, Chief Revenue Officer",
            "David Obstler, Chief Financial Officer",
        ],
        {"David Obstler"},
    ),
    (
        "Mayo Clinic",
        "Clinical Research Coordinator",
        "",
        ["Gianrico Farrugia, President and CEO", "Jane Roe, Chief Technology Officer"],
        {None},
    ),
    (
        "Brookings",
        "Policy Analyst",
        "",
        ["Jane Roe, General Counsel", "Al Poe, President and CEO"],
        {None},
    ),
    (
        "SpaceX",
        "RF Communications Engineer",
        "",
        ["Jane Roe, Chief Marketing Officer", "Al Poe, Chief Executive Officer"],
        {None},
    ),
    (
        "PwC",
        "Tax Associate",
        "",
        ["Jane Roe, Chief Financial Officer", "Paul Griggs, Senior Partner and CEO"],
        {None},
    ),
]


def main() -> int:
    from firmfinds.services import language_model

    llm = language_model(Budget(max_llm_calls=len(CASES) + 5, max_seconds=900))
    right = 0
    for company, role, team, people, expected in CASES:
        job = Posting(company=company, role=role, team=team)
        leader = pick_leader([Line(text, (1,)) for text in people], job, llm, RunLog())
        name = leader.text.split(",")[0] if leader else None
        ok = name in expected
        right += ok
        shown = name or "the CEO alone"
        print(f"{'✓' if ok else '✗'} {role} ({team or 'no team'}) at {company}: {shown}")
    print(f"\n{right} of {len(CASES)} as expected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
