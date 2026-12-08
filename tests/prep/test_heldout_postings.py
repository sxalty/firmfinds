"""The prep sheet's rules on postings from fields they weren't written from
(evals/heldout_postings.json): banking, nursing, law, retail and more. A failure here is
fixed by a rule about a kind of input, never by a word taken from the failing posting."""

import pytest

from evals.heldout import all_checks

CHECKS = list(all_checks())


@pytest.mark.parametrize(
    ("case", "check", "ok", "gave"), CHECKS, ids=[f"{c[0]}: {c[1]}"[:90] for c in CHECKS]
)
def test_a_posting_from_another_field_gets_what_a_person_expects(case, check, ok, gave):
    assert ok, f"{case}: {check} → {gave}"
