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


def test_plain_http_results_become_https_so_the_brief_can_link_them(tmp_path):
    # Regression (debug round, 2026-10-27): Duolingo's investor pages came back as
    # http://, and the brief page turns non-https links into dead ones.
    class HttpClient(FakeClient):
        def search(self, **params):
            answer = super().search(**params)
            answer["results"][0]["url"] = "http://investors.acme.example/q2"
            return answer

    [result] = tavily(tmp_path, HttpClient()).search(QUERY, step())

    assert result.url == "https://investors.acme.example/q2"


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

    def __init__(self):
        super().__init__()
        self.sent: list[dict] = []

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
            "usage": {"credits": 1},
        }


def test_searches_ask_for_the_cheap_basic_depth_and_report_their_real_cost(tmp_path):
    # "advanced" depth costs 2 credits a search; the real cost is read from "usage".
    client = RecordingClient()
    query = SearchQuery(group="news_deals", query="Acme deals", topic="news", time_range="year")

    tavily(tmp_path, client).search(query, step())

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


def test_search_results_fill_gaps_with_sensible_values(tmp_path):
    results = tavily(tmp_path, RecordingClient()).search(QUERY, step())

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


def test_the_cache_lasts_24_hours_by_default(tmp_path):
    service = TavilyService("tvly-test", Budget(), tmp_path / "cache")

    assert service.cache_seconds == 24 * 3600


@pytest.mark.parametrize(
    "name", ["InvalidAPIKeyError", "MissingAPIKeyError", "BadRequestError", "ForbiddenError"]
)
def test_errors_that_retrying_cannot_fix_are_not_retried(tmp_path, name):
    permanent = type(name, (Exception,), {})
    client = FakeClient([permanent("no")])

    with pytest.raises(permanent):
        tavily(tmp_path, client).search(QUERY, step())

    assert client.calls == 1


def test_temporary_failures_are_tried_three_times_with_growing_waits(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr("time.sleep", waits.append)
    client = FakeClient([ConnectionError("reset")] * 3)

    with pytest.raises(ConnectionError):
        tavily(tmp_path, client).search(QUERY, step())

    assert client.calls == 3
    assert waits == [1, 2]
