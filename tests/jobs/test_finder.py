"""What a careers-page search is asked for: the company, its website when known, and a word
for a Workday site (jobs/finder.py). Prep sheets read the company's other open roles with it
(prep/roles.py)."""

import pytest

from firmfinds.jobs.finder import MAX_FIELD_CHARS, JobCriteria, clean_job_criteria
from firmfinds.research.graph import InvalidInput


def test_a_company_alone_is_enough_and_spaces_are_tidied():
    criteria = clean_job_criteria("  Acme   Corp ", " acme.example ")

    assert criteria == JobCriteria("Acme Corp", "acme.example", "")


@pytest.mark.parametrize(
    "arguments, message",
    [
        (("",), "Enter a company."),
        (("   ",), "Enter a company."),
        (("x" * (MAX_FIELD_CHARS + 1),), "Keep the company under"),
        (("Acme", "", "x" * (MAX_FIELD_CHARS + 1)), "Keep the field under"),
        (("Acme", "a" * 201), "That website is too long."),
    ],
)
def test_bad_input_is_explained(arguments, message):
    with pytest.raises(InvalidInput, match=message):
        clean_job_criteria(*arguments)
