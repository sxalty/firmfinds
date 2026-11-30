"""Every step of a run, named once (core/steps.py)."""

from firmfinds.core.steps import (
    ANALYSTS,
    CHECK_TALK,
    FACT_CHECK,
    FETCH_PROFILE,
    FINALIZE,
    FIND_COMPANY_PAGES,
    PICK_VALUES_AND_STEPS,
    READ_POSTING,
    SEARCH,
    STEPS,
    TALKING_POINTS,
    WRITE_BRIEF,
    is_research_step,
    is_sheet_step,
    step_named,
)


def test_each_step_has_a_name_of_its_own():
    names = [step.name for step in STEPS]

    assert len(names) == len(set(names))


def test_a_step_run_once_per_part_is_found_by_each_part():
    assert step_named(SEARCH.of("people")) is SEARCH
    assert step_named("6 analyst (financials)") is ANALYSTS["financials"]
    assert step_named("3 searching") is None  # the step's own name, then a space
    assert step_named("11 expert_review") is None  # no such step (an old log's)


def test_a_brief_and_a_sheet_each_name_their_own_backup_models():
    """The note about a backup AI model tells a brief's steps from a sheet's by how their
    names start, so a step renamed against that rule would go unnamed in its note."""
    brief = [FETCH_PROFILE, *ANALYSTS.values(), WRITE_BRIEF, FACT_CHECK, FINALIZE]
    sheet = [READ_POSTING, TALKING_POINTS, CHECK_TALK, FIND_COMPANY_PAGES, PICK_VALUES_AND_STEPS]

    assert all(is_research_step(step.name) and not is_sheet_step(step.name) for step in brief)
    assert all(is_sheet_step(step.name) and not is_research_step(step.name) for step in sheet)
