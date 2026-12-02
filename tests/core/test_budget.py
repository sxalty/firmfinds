"""Per-run limits. Aimed at mutants that survived
mutation testing (Meta's mutation-guided method): each test fails if the money
arithmetic is changed."""

import pytest

from firmfinds.core.budget import Budget, BudgetExceeded


def test_reserved_credits_add_up_and_the_cap_counts_them_all():
    budget = Budget(max_credits=5)

    budget.reserve_credits(2)
    budget.reserve_credits(3)

    assert budget.credits_used == 5  # up to the cap exactly
    with pytest.raises(BudgetExceeded):
        budget.reserve_credits(1)
    budget.settle_credits(reserved=3, actual=0)  # e.g. the call failed
    assert budget.credits_used == 2


def test_a_refund_adds_back_to_what_the_pool_still_had():
    budget = Budget(pool_credits={"analysts": 2})
    budget.reserve_pool(("analysts",), 1)

    budget.refund_pool("analysts", 1)

    assert budget.pool_credits["analysts"] == 2


def test_an_unknown_pool_has_no_credits():
    budget = Budget(pool_credits={"analysts": 1})

    with pytest.raises(BudgetExceeded):
        budget.reserve_pool(("people",), 1)


def test_time_left_shrinks_as_time_passes(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    budget = Budget(max_seconds=150, started=now[0])

    now[0] += 100

    assert budget.time_left() == pytest.approx(50)
