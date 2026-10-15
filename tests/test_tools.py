import pytest

from company_brief.models import Source
from company_brief.services import Budget, BudgetExceeded, StepRecord
from company_brief.tools import FindInSources, source_tools


def find(sources: list[Source], text: str) -> str:
    find_tool = source_tools(sources)[1]
    step = StepRecord(name="review", started_at="", input="")
    return find_tool.run(FindInSources(text=text, reason="check"), step)


def test_find_in_sources_shows_matches_from_every_source():
    # Regression: "May" matched 6 times in early sources, so the reviewer never saw
    # "May 5, 2025" in source [16] and wrongly called the date unsupported.
    noisy = Source(
        id=1,
        url="https://a.example",
        title="A",
        groups=["overview"],
        content="May we email you? " * 20,
    )
    dated = Source(
        id=16,
        url="https://b.example",
        title="B",
        groups=["news_deals"],
        content="Eppo News May 5, 2025",
    )

    result = find([noisy, dated], "may")

    assert "[16] …Eppo News May 5, 2025…" in result
    assert result.count("[1] …") == 2
    assert "Use ReadSource for the full text of [1]" in result


def test_find_in_sources_reports_no_match():
    source = Source(id=1, url="https://a.example", title="A", groups=["overview"], content="x")

    assert find([source], "market cap") == "“market cap” does not appear in any source."


def test_two_agents_cannot_both_take_the_last_pool_credit():
    # Regression: the pool was checked, then charged after the network call, so two
    # parallel analysts could both spend the last credit.
    budget = Budget()
    budget.pool_credits["analysts"] = 1

    budget.reserve_pool(("analysts",), 1)
    with pytest.raises(BudgetExceeded):
        budget.reserve_pool(("analysts",), 1)


def test_people_analyst_uses_its_own_credit_before_the_shared_pool():
    # Regression: the other analysts used up the shared pool before the People analyst
    # could look up leaders' titles.
    budget = Budget()
    budget.pool_credits["analysts"] = 0

    assert budget.reserve_pool(("people", "analysts"), 1) == "people"
    with pytest.raises(BudgetExceeded):
        budget.reserve_pool(("people", "analysts"), 1)


def test_credit_reservations_respect_the_cap_and_settle_to_the_real_cost():
    budget = Budget(max_credits=2)

    budget.reserve_credits(2)
    with pytest.raises(BudgetExceeded):
        budget.reserve_credits(1)
    budget.settle_credits(reserved=2, actual=0)  # e.g. the call failed

    assert budget.credits_used == 0
