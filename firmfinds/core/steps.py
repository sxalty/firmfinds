"""Every step of a run, named once: the name the run log records, which AI
models answer it (`job`, ai/lumen.py), the progress line the page shows while it runs
(`stage`, web/runs.py), and how a note about a backup AI model names it when its name
doesn't read well (`title`).

Typed where each step runs and matched as text elsewhere, a name could change in one place
and not the other: renaming the writer's step would move it to the fast models, with every
test still passing.

A brief's own steps start with a number and a prep sheet's with "P": that tells which
backup-model note names a step (is_research_step, is_sheet_step).
"""

from dataclasses import dataclass
from typing import Literal

from firmfinds.core.models import ResearchGroup

# Which list of AI models answers a step (ai/lumen.py): "careful" for calls whose mistakes
# reach the reader, "check" for the checks that must follow their sources over page text
# and memory, "fast" for everything else.
Job = Literal["fast", "careful", "check"]


@dataclass(frozen=True)
class Step:
    name: str
    job: Job = "fast"
    stage: str | None = None  # None: the page doesn't show it
    title: str | None = None

    def of(self, part: str) -> str:
        """The name for one copy of a step that runs once per part: "3 search (people)"."""
        return f"{self.name} ({part})"


# ----- The company's brief (research/graph.py) -----

FETCH_PROFILE = Step("1 fetch_profile", stage="Reading the company's website")
WIKIPEDIA = Step("1 wikipedia")
PLAN_QUERIES = Step("2 plan_queries", stage="Planning the searches")
SEARCH = Step("3 search", stage="Searching the web")  # one per query: SEARCH.of(group)
SELECT_SOURCES = Step("4 select_sources", stage="Choosing the best sources")
EXTRACT_SOURCES = Step("5 extract_sources", stage="Reading the sources")
ANALYSTS: dict[ResearchGroup, Step] = {
    "overview": Step("6 analyst (overview)", stage="Understanding the business"),
    "financials": Step("6 analyst (financials)", stage="Checking the finances"),
    "news_deals": Step("6 analyst (news_deals)", stage="Looking for news and deals"),
    "people": Step("6 analyst (people)", stage="Finding the right people"),
}
WRITE_BRIEF = Step("7 write_brief", job="careful", stage="Writing the brief")
CHECK_BRIEF = Step("8 check_brief", stage="Checking every claim has a source")
FACT_CHECK = Step("9 fact_check", job="check", stage="Fact-checking claims against their sources")
FINALIZE = Step("10 finalize", stage="Formatting")

# Around the brief (web/runs.py): no AI and no progress line.
SHARED_LINKS = Step("shared links")
SAVE_SHARED_LINKS = Step("save shared links")
SAVE_TO_ACCOUNT = Step("save to account")

# ----- The prep sheet (prep/ and web/) -----

READ_POSTING = Step("P1 read_posting")
# The talking points are written like a brief and checked like one.
TALKING_POINTS = Step(
    "P2 talking_points", job="careful", stage="Writing talking points and questions"
)
CHECK_TALK = Step(
    "P3 check_talk",
    job="check",
    stage="Checking them against the sheet's facts",
    title="talking-points check",
)
PICK_LEADER = Step("P4 pick_leader", title="leader pick")
FIND_COMPANY_PAGES = Step("P5a find_company_pages", stage="Reading the company's own pages")
PICK_VALUES_AND_STEPS = Step(
    "P5b pick_values_and_steps",
    stage="Finding its values and interview steps",
    title="values and interview steps",
)
SAVE_PACK = Step("save pack")

# ----- On their own -----

PRACTICE_FEEDBACK = Step("Q1 practice_feedback", job="careful")
WEBSITE_LOOKUP = Step("website lookup")  # discovery/lookup.py

# Every step, grouped as above. Nothing depends on this order: the page adds a progress
# line when a step starts.
STEPS: tuple[Step, ...] = (
    FETCH_PROFILE,
    WIKIPEDIA,
    PLAN_QUERIES,
    SEARCH,
    SELECT_SOURCES,
    EXTRACT_SOURCES,
    *ANALYSTS.values(),
    WRITE_BRIEF,
    CHECK_BRIEF,
    FACT_CHECK,
    FINALIZE,
    SHARED_LINKS,
    SAVE_SHARED_LINKS,
    SAVE_TO_ACCOUNT,
    READ_POSTING,
    TALKING_POINTS,
    CHECK_TALK,
    PICK_LEADER,
    FIND_COMPANY_PAGES,
    PICK_VALUES_AND_STEPS,
    SAVE_PACK,
    PRACTICE_FEEDBACK,
    WEBSITE_LOOKUP,
)


def step_named(name: str) -> Step | None:
    """The step a run-log name belongs to ("3 search (people)" is SEARCH's), or None for a
    name no step has: a test's or an eval's own step."""
    return next(
        (step for step in STEPS if name == step.name or name.startswith(f"{step.name} ")), None
    )


def is_research_step(name: str) -> bool:
    """A step of the brief's own ("9 fact_check"), not of the prep sheet cut from it ("P2
    talking_points"), which names its own backup models (prep/pack.py)."""
    return name[:1].isdigit()


def is_sheet_step(name: str) -> bool:
    """One of a prep sheet's own AI steps ("P2 talking_points"), not the brief's."""
    return name.startswith("P")
