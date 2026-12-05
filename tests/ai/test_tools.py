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


class FakePages:
    """Extract that returns given page texts, so ReadPage needs no network."""

    def __init__(self, pages: dict[str, str]):
        self.pages = pages

    def extract(self, urls, step):
        return {url: self.pages[url] for url in urls if url in self.pages}


def read_page(pages: dict[str, str], url: str):
    services = fake_services()
    services.search = FakePages(pages)
    services.sources.seed([])
    tool = next(
        t for t in web_tools(services, ("analysts",), "overview", []) if t.name == "ReadPage"
    )
    step = StepRecord(name="t")
    return tool.run(ReadPage(url=url, reason="r"), step), services


def test_read_page_refuses_unsafe_addresses_without_spending_credits():
    answer, services = read_page({}, "http://localhost:8000")

    assert answer == "Refused: give a full https:// URL."
    assert services.budget.pool_credits["analysts"] == 2


def test_read_page_says_when_a_page_cant_be_read():
    answer, _ = read_page({"https://acme.example/app": "* [Menu](/)"}, "https://acme.example/app")

    assert answer.startswith("Could not read that page")


def test_read_page_numbers_a_readable_page_as_a_new_source():
    url = "https://acme.example/about"
    page = "Acme was founded in 2010 and sells monitoring software to banks."

    answer, services = read_page({url: page}, url)

    assert answer.startswith("[1]") and "founded in 2010" in answer
    assert services.sources.add(url, url, page, "overview").id == 1  # already numbered


def test_read_page_still_reads_when_the_search_credits_are_spent():
    # Regression: each read held a pool credit though reads are free, so once two searches
    # spent the pool, every read was refused and the analyst never saw the pages it found.
    url = "https://acme.example/about"
    services = fake_services()
    services.search = FakePages({url: "Acme was founded in 2010 and sells software to banks."})
    services.sources.seed([])
    services.budget.pool_credits["analysts"] = 0
    tool = next(
        t for t in web_tools(services, ("analysts",), "overview", []) if t.name == "ReadPage"
    )

    answer = tool.run(ReadPage(url=url, reason="r"), StepRecord(name="t"))

    assert "founded in 2010" in answer
    assert services.budget.pool_credits["analysts"] == 0


def test_search_web_with_no_results_says_so():
    class NoResults:
        def search(self, query, step):
            return []

    services = fake_services()
    services.search = NoResults()
    tool = next(
        t for t in web_tools(services, ("analysts",), "overview", []) if t.name == "SearchWeb"
    )
    step = StepRecord(name="t")

    assert tool.run(tool.args_schema(query="acme cto", reason="r"), step) == "No results."
