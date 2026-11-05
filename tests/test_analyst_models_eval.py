"""The analyst model comparison must apply the criteria agreed with 2026-11-04."""

from evals.analyst_models import (
    fact_check_counts,
    failed_criteria,
    model_summary,
    turn_order,
)


def row(facts=40, claims=20, removed=2, seconds=80.0, fell_back=False):
    return {
        "facts": facts,
        "claims": claims,
        "removed": removed,
        "seconds": seconds,
        "tokens": 1000,
        "fell_back": fell_back,
    }


BASELINE = model_summary([row()])


def test_a_clearly_better_model_passes():
    assert failed_criteria(model_summary([row(facts=45, removed=1)]), BASELINE) == []


def test_each_criterion_can_fail_a_model():
    assert "fewer facts" in failed_criteria(model_summary([row(facts=39, removed=1)]), BASELINE)
    assert "removed share not lower" in failed_criteria(model_summary([row(facts=45)]), BASELINE)
    slow = model_summary([row(facts=45, removed=1, seconds=120)])
    assert "a brief took 120 s or more" in failed_criteria(slow, BASELINE)
    backup = model_summary([row(facts=45, removed=1, fell_back=True)])
    assert "a backup model answered" in failed_criteria(backup, BASELINE)


def test_one_slow_brief_fails_even_if_the_average_is_fine():
    runs = [row(facts=45, removed=1, seconds=40), row(facts=45, removed=1, seconds=130)]
    assert model_summary(runs)["slowest_seconds"] == 130


def test_removed_claims_are_counted_from_the_fact_check_log():
    output = (
        '{"checks":[{"verdict":"supported"},{"verdict":"partly"},'
        '{"verdict":"not_supported"},{"verdict":"contradicted"}]}'
    )
    steps = [{"name": "6 analyst (people)"}, {"name": "9 fact_check", "output": output}]
    assert fact_check_counts(steps) == (4, 2)


def test_a_brief_without_a_fact_check_counts_no_claims():
    assert fact_check_counts([{"name": "7 write_brief"}]) == (0, 0)


def test_each_model_goes_first_in_turn():
    models = ("flash", "beam")
    assert [turn_order(models, n)[0] for n in range(3)] == ["flash", "beam", "flash"]
    assert set(turn_order(models, 1)) == set(models)
