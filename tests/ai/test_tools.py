import pytest

from firmfinds.ai.tools import FindInSources, ReadPage, source_tools, web_tools
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import Source
from firmfinds.core.run_log import StepRecord
from tests.fakes import fake_services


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


def test_reading_a_source_that_does_not_exist_lists_the_valid_ids():
    source = Source(id=3, url="https://a.example", title="A", groups=["overview"], content="x")
    read_source = source_tools([source])[0]
    step = StepRecord(name="t", started_at="", input="")

    answer = read_source.run(read_source.args_schema(source_id=9, reason="r"), step)

    assert answer == "No source [9]. Valid ids: [3]."


def test_finding_a_single_character_is_refused():
    assert find([], "a") == "Refused: search for at least 2 characters."
