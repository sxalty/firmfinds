import pytest

from firmfinds.ai.tools import ReadPage, web_tools
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.run_log import StepRecord
from tests.fakes import fake_services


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


class FakePages:
    """Extract that returns given page texts, so ReadPage needs no network."""

    def __init__(self, pages: dict[str, str]):
        self.pages = pages

    def extract(self, urls, step):
        return {url: self.pages[url] for url in urls if url in self.pages}


def read_page(tmp_path, pages: dict[str, str], url: str):
    services, _ = fake_services(tmp_path)
    services.search = FakePages(pages)
    services.sources.seed([])
    tool = next(
        t for t in web_tools(services, ("analysts",), "overview", []) if t.name == "ReadPage"
    )
    step = StepRecord(name="t", started_at="", input="")
    return tool.run(ReadPage(url=url, reason="r"), step), services


def test_read_page_refuses_unsafe_addresses_without_spending_credits(tmp_path):
    answer, services = read_page(tmp_path, {}, "http://localhost:8000")

    assert answer == "Refused: give a full https:// URL."
    assert services.budget.pool_credits["analysts"] == 2


def test_read_page_says_when_a_page_cant_be_read(tmp_path):
    answer, _ = read_page(
        tmp_path, {"https://acme.example/app": "* [Menu](/)"}, "https://acme.example/app"
    )

    assert answer.startswith("Could not read that page")


def test_read_page_numbers_a_readable_page_as_a_new_source(tmp_path):
    url = "https://acme.example/about"
    page = "Acme was founded in 2010 and sells monitoring software to banks."

    answer, services = read_page(tmp_path, {url: page}, url)

    assert answer.startswith("[1]") and "founded in 2010" in answer
    assert services.sources.add(url, url, page, "overview").id == 1  # already numbered


def test_search_web_with_no_results_says_so(tmp_path):
    class NoResults:
        def search(self, query, step):
            return []

    services, _ = fake_services(tmp_path)
    services.search = NoResults()
    tool = next(
        t for t in web_tools(services, ("analysts",), "overview", []) if t.name == "SearchWeb"
    )
    step = StepRecord(name="t", started_at="", input="")

    assert tool.run(tool.args_schema(query="acme cto", reason="r"), step) == "No results."
