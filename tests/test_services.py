"""The Tavily wrapper decides whether a run spends credits, so its cache, retries, and
credit counting are tested with a fake client (no network, no credits)."""

import pytest

from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import SearchQuery
from firmfinds.core.run_log import StepRecord
from firmfinds.core.search import TavilyService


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

    def extract(self, **params):
        self.calls += 1
        return {
            "results": [{"url": url, "raw_content": f"text of {url}"} for url in params["urls"]],
            "usage": {"credits": 1},
        }


def tavily(tmp_path, client, cache_hours=24, budget=None) -> TavilyService:
    service = TavilyService("tvly-test", budget or Budget(), tmp_path / "cache", cache_hours)
    service.client = client
    return service


def step() -> StepRecord:
    return StepRecord(name="test", started_at="", input="")


QUERY = SearchQuery(group="overview", query="Acme news")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def test_a_repeated_search_comes_from_the_cache_and_costs_nothing(tmp_path):
    client = FakeClient()
    service = tavily(tmp_path, client)

    first, second = step(), step()
    service.search(QUERY, first)
    results = service.search(QUERY, second)

    assert client.calls == 1
    assert (first.credits, second.credits, second.cache_hits) == (1, 0, 1)
    assert service.budget.credits_used == 1
    assert results[0].url == "https://a.example"


def test_an_expired_cache_is_fetched_again(tmp_path):
    client = FakeClient()
    service = tavily(tmp_path, client, cache_hours=0)

    service.search(QUERY, step())
    service.search(QUERY, step())

    assert client.calls == 2


def test_temporary_failures_are_retried(tmp_path):
    client = FakeClient(failures=[TimeoutError("slow"), ConnectionError("reset")])
    service = tavily(tmp_path, client)
    record = step()

    service.search(QUERY, record)

    assert client.calls == 3
    assert record.retries == 2


def test_used_up_credits_are_not_retried_and_nothing_is_charged(tmp_path):
    client = FakeClient(failures=[UsageLimitExceededError("plan limit")])
    service = tavily(tmp_path, client)

    with pytest.raises(UsageLimitExceededError):
        service.search(QUERY, step())

    assert client.calls == 1
    assert service.budget.credits_used == 0  # the reservation was refunded


def test_a_call_over_the_runs_credit_limit_is_refused_before_it_is_made(tmp_path):
    client = FakeClient()
    service = tavily(tmp_path, client, budget=Budget(max_credits=1))
    service.search(QUERY, step())

    with pytest.raises(BudgetExceeded):
        service.search(SearchQuery(group="overview", query="Acme deals"), step())

    assert client.calls == 1


def test_extract_reserves_one_credit_per_five_pages_and_settles_the_real_cost(tmp_path):
    client = FakeClient()
    service = tavily(tmp_path, client)
    urls = [f"https://acme.example/{n}" for n in range(7)]
    record = step()

    pages = service.extract(urls, record)

    assert pages[urls[6]] == f"text of {urls[6]}"
    assert record.credits == 1  # Tavily reported 1, though 2 were reserved
    assert service.budget.credits_used == 1


def test_a_busy_gemini_is_retried_after_waiting():
    # Regression (2026-10-16): "503: high demand" made two briefs fail after their search
    # credits were spent; two quick retries weren't enough.
    from firmfinds.ai.language_model import call_patiently

    answers = [Exception("503 UNAVAILABLE: high demand"), Exception("429 RESOURCE_EXHAUSTED")]

    def call():
        if answers:
            raise answers.pop(0)
        return "ok"

    record = step()
    assert call_patiently(call, Budget(), record) == "ok"
    assert record.retries == 2


def test_other_gemini_errors_are_not_retried():
    from firmfinds.ai.language_model import call_patiently

    calls = []

    def call():
        calls.append(1)
        raise ValueError("bad request")

    with pytest.raises(ValueError):
        call_patiently(call, Budget(), step())
    assert len(calls) == 1


def test_no_waiting_when_the_run_is_almost_out_of_time():
    from firmfinds.ai.language_model import call_patiently

    budget = Budget(max_seconds=10)  # less time than a wait plus the next step needs

    with pytest.raises(Exception, match="503"):
        call_patiently(lambda: (_ for _ in ()).throw(Exception("503")), budget, step())


@pytest.mark.parametrize(
    "error, words",
    [
        (Exception("503 UNAVAILABLE. {'error': {'code': 503}}"), "the AI service was busy"),
        (Exception("429 RESOURCE_EXHAUSTED"), "free requests ran out"),
        (TimeoutError("Gemini timed out"), "it took too long"),
        (KeyError("x"), "something unexpected went wrong"),
    ],
)
def test_errors_are_explained_in_plain_words(error, words):
    # Regression (Rappi, WSO2 briefs): readers saw "503 UNAVAILABLE. {'error': {...}}".
    from firmfinds.ai.language_model import plain_error

    assert words in plain_error(error)
    assert "{" not in plain_error(error)
