"""The Tavily wrapper decides whether a run spends credits, so its retries and
credit counting are tested with a fake client (no network, no credits)."""

import pytest

from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import SearchQuery
from firmfinds.core.run_log import StepRecord
from firmfinds.core.search import TavilyService
from firmfinds.research.page_reader import OwnPageReader


class UsageLimitExceededError(Exception):
    """Named like Tavily's error for used-up credits, which must not be retried."""


class FakeClient:
    def __init__(self, failures: list[Exception] | None = None):
        self.calls = 0
        self.failures = failures or []

    def search(self, **params):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return {
            "results": [{"url": "https://a.example", "title": "A", "content": "x", "score": 0.9}],
            "usage": {"credits": 1},
        }


def tavily(client, budget=None) -> TavilyService:
    """No cache: the shared cache is tested in test_shared_searches.py."""
    service = TavilyService("tvly-test", budget or Budget())
    service.client = client
    return service


def step() -> StepRecord:
    return StepRecord(name="test")


QUERY = SearchQuery(group="overview", query="Acme news")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def test_plain_http_results_become_https_so_the_brief_can_link_them():
    # Regression: Duolingo's investor pages came back as
    # http://, and the brief page turns non-https links into dead ones.
    class HttpClient(FakeClient):
        def search(self, **params):
            answer = super().search(**params)
            answer["results"][0]["url"] = "http://investors.acme.example/q2"
            return answer

    [result] = tavily(HttpClient()).search(QUERY, step())

    assert result.url == "https://investors.acme.example/q2"


def test_an_unreadable_address_in_the_results_leaves_the_other_pages_read_in_full():
    """Regression: one result Python couldn't read ("https://acme.example]/careers") made
    the page reader fail for every chosen page, so a brief was written from search
    snippets alone, with a step problem on the sheet."""
    addresses = [
        "https://acme.example/news",
        "https://acme.example]/careers",
        "https://b.example/q3",
    ]

    class SomeUnreadable(FakeClient):
        def search(self, **params):
            answer = super().search(**params)
            answer["results"] = [
                {"url": url, "title": url, "content": "snippet", "score": 0.5} for url in addresses
            ]
            return answer

    article = (
        "<html><body><p>" + "Acme builds rockets for small satellites. " * 20 + "</p></body></html>"
    )

    def get(url):
        return url, "" if url.endswith("/robots.txt") else article

    results = tavily(SomeUnreadable()).search(QUERY, step())
    pages = OwnPageReader(search=None, get=get).extract([r.url for r in results], step())  # type: ignore[arg-type]

    assert [r.url for r in results] == [addresses[0], addresses[2]]
    assert set(pages) == {addresses[0], addresses[2]}
    assert all("small satellites" in text for text in pages.values())


def test_temporary_failures_are_retried():
    client = FakeClient(failures=[TimeoutError("slow"), ConnectionError("reset")])
    service = tavily(client)
    record = step()

    service.search(QUERY, record)

    assert client.calls == 3


def test_used_up_credits_are_not_retried_and_nothing_is_charged():
    client = FakeClient(failures=[UsageLimitExceededError("plan limit")])
    service = tavily(client)

    with pytest.raises(UsageLimitExceededError):
        service.search(QUERY, step())

    assert client.calls == 1
    assert service.budget.credits_used == 0  # the reservation was refunded


def test_a_call_over_the_runs_credit_limit_is_refused_before_it_is_made():
    client = FakeClient()
    service = tavily(client, budget=Budget(max_credits=1))
    service.search(QUERY, step())

    with pytest.raises(BudgetExceeded):
        service.search(SearchQuery(group="overview", query="Acme deals"), step())

    assert client.calls == 1


def test_a_busy_ai_is_retried_after_waiting():
    # Regression: "503: high demand" made two briefs fail after their search
    # credits were spent; two quick retries weren't enough.
    from firmfinds.ai.language_model import call_patiently

    answers = [Exception("503 UNAVAILABLE: high demand"), Exception("429 RESOURCE_EXHAUSTED")]

    def call():
        if answers:
            raise answers.pop(0)
        return "ok"

    assert call_patiently(call, Budget()) == "ok"
    assert not answers  # both busy answers were waited out


def test_other_ai_errors_are_not_retried():
    from firmfinds.ai.language_model import call_patiently

    calls = []

    def call():
        calls.append(1)
        raise ValueError("bad request")

    with pytest.raises(ValueError):
        call_patiently(call, Budget())
    assert len(calls) == 1


def test_no_waiting_when_the_run_is_almost_out_of_time():
    from firmfinds.ai.language_model import call_patiently

    budget = Budget(max_seconds=10)  # less time than a wait plus the next step needs
    calls = []

    def busy():
        calls.append(1)
        raise Exception("503")

    with pytest.raises(Exception, match="503"):
        call_patiently(busy, budget)
    assert len(calls) == 1  # given up at once, not retried


def test_the_same_page_found_twice_keeps_one_number_both_groups_and_the_longer_text():
    from firmfinds.core.sources import SourceRegistry

    sources = SourceRegistry()
    first = sources.add("https://a.example", "A", "short", "overview")

    again = sources.add("https://a.example", "A", "a much longer text", "people")

    assert again.id == first.id
    assert again.groups == ["overview", "people"]
    assert again.content == "a much longer text"


# ----- Aimed at mutants that survived mutation testing -----


class RecordingClient(FakeClient):
    """Remembers what was sent to Tavily and answers like Tavily, with gaps."""

    def __init__(self, credits: int = 1):
        super().__init__()
        self.sent: list[dict] = []
        self.credits = credits

    def search(self, **params):
        self.sent.append(params)
        return {
            "results": [
                {
                    "url": "https://a.example",
                    "title": "A",
                    "content": "snippet",
                    "score": 0.7,
                    "published_date": "2026-09-01",
                },
                {"url": "https://b.example"},  # no title, content, score, or date
            ],
            "usage": {"credits": self.credits},
        }


def test_searches_ask_for_the_cheap_basic_depth_and_report_their_real_cost():
    # "advanced" depth costs 2 credits a search; the real cost is read from "usage".
    client = RecordingClient(credits=2)
    query = SearchQuery(group="news_deals", query="Acme deals", topic="news", time_range="year")
    budget, searched = Budget(), step()

    tavily(client, budget).search(query, searched)

    assert client.sent == [
        {
            "query": "Acme deals",
            "search_depth": "basic",
            "topic": "news",
            "max_results": 6,
            "include_usage": True,
            "time_range": "year",
        }
    ]
    assert budget.credits_used == searched.credits == 2


def test_search_results_fill_gaps_with_sensible_values():
    results = tavily(RecordingClient()).search(QUERY, step())

    first, second = results
    assert (first.title, first.snippet, first.score, first.published_date) == (
        "A",
        "snippet",
        0.7,
        "2026-09-01",
    )
    assert (second.title, second.snippet, second.score, second.published_date) == (
        "https://b.example",
        "",
        0,
        None,
    )


@pytest.mark.parametrize(
    "name", ["InvalidAPIKeyError", "MissingAPIKeyError", "BadRequestError", "ForbiddenError"]
)
def test_errors_that_retrying_cannot_fix_are_not_retried(name):
    permanent = type(name, (Exception,), {})
    client = FakeClient([permanent("no")])

    with pytest.raises(permanent):
        tavily(client).search(QUERY, step())

    assert client.calls == 1


def test_temporary_failures_are_tried_three_times_with_growing_waits(monkeypatch):
    waits = []
    monkeypatch.setattr("time.sleep", waits.append)
    client = FakeClient([ConnectionError("reset")] * 3)

    with pytest.raises(ConnectionError):
        tavily(client).search(QUERY, step())

    assert client.calls == 3
    assert waits == [1, 2]
