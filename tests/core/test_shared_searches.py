"""Search results are kept only in the database, so they survive Render's free server
sleeping (its disk is wiped), and a database problem never stops a search."""

import json
import threading
import time
from functools import partial

import pytest

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import PostgresStore, Usage
from firmfinds.core.budget import Budget
from firmfinds.core.models import SearchQuery
from firmfinds.core.run_log import StepRecord
from firmfinds.core.search import TavilyService
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.web.app import create_app
from tests.core.test_services import FakeClient


class FakeTable:
    """The search_cache table in memory: the SQL is checked against Supabase separately
    (test_shared_searches_postgres.py)."""

    def __init__(self, fail: bool = False):
        self.rows: dict[str, tuple[dict, float]] = {}
        self.fail = fail

    def run(self, query, values: tuple) -> list[tuple]:
        if self.fail:
            raise ConnectionError("database unreachable")
        if query.startswith("SELECT"):
            key, max_seconds = values
            if key in self.rows and time.time() - self.rows[key][1] < max_seconds:
                return [(self.rows[key][0],)]
            return []
        if query.startswith("INSERT"):
            self.rows[values[0]] = (json.loads(values[1]), time.time())
        return []


QUERY = SearchQuery(group="news_deals", query="Acme news", topic="news", time_range="year")


def step() -> StepRecord:
    return StepRecord(name="test", started_at="", input="")


def server(client: FakeClient, table: FakeTable | None, cache_hours: float = 24) -> TavilyService:
    """One server's Tavily service, with the shared table (or no database at all)."""
    shared = SharedSearches(table) if table is not None else None
    service = TavilyService("tvly-test", Budget(), shared=shared, cache_hours=cache_hours)
    service.client = client
    return service


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def test_a_search_is_free_after_the_server_restarts(tmp_path, monkeypatch):
    """Manual check: research a company, let the server sleep, research it again."""
    monkeypatch.chdir(tmp_path)
    client, table = FakeClient(), FakeTable()
    before_sleep = server(client, table)
    after_sleep = server(client, table)  # a fresh server

    first, second = step(), step()
    before_sleep.search(QUERY, first)
    results = after_sleep.search(QUERY, second)

    assert client.calls == 1
    assert (first.credits, second.credits, second.cache_hits) == (1, 0, 1)
    assert after_sleep.budget.credits_used == 0
    assert results[0].url == "https://a.example"
    assert list(tmp_path.iterdir()) == []  # nothing written to the server's disk


def test_a_result_gone_from_the_database_is_searched_again():
    # 2026-11-04: Supabase is the only cache, so emptying it really empties it.
    client, table = FakeClient(), FakeTable()
    service = server(client, table)
    service.search(QUERY, step())
    table.rows.clear()

    again = step()
    service.search(QUERY, again)

    assert client.calls == 2
    assert again.cache_hits == 0


def test_an_expired_result_is_fetched_again():
    client, table = FakeClient(), FakeTable()
    service = server(client, table, cache_hours=0)

    service.search(QUERY, step())
    service.search(QUERY, step())

    assert client.calls == 2


def test_the_cache_lasts_24_hours_by_default():
    assert server(FakeClient(), FakeTable()).cache_seconds == 24 * 3600


def test_without_a_database_nothing_is_cached(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = FakeClient()
    service = server(client, None)

    service.search(QUERY, step())
    service.search(QUERY, step())

    assert client.calls == 2
    assert list(tmp_path.iterdir()) == []


def test_a_database_problem_still_searches():
    client = FakeClient()
    service = server(client, FakeTable(fail=True))

    first = step()
    results = service.search(QUERY, first)

    assert client.calls == 1
    assert first.credits == 1
    assert results[0].url == "https://a.example"


def test_different_settings_are_different_searches():
    client, table = FakeClient(), FakeTable()
    server(client, table).search(QUERY, step())

    other = QUERY.model_copy(update={"time_range": None, "topic": "general"})
    server(client, table).search(other, step())

    assert client.calls == 2


def test_only_the_live_site_keeps_searches_in_the_database():
    from firmfinds.accounts.usage import MemoryStore, PostgresStore
    from firmfinds.services import real_services
    from firmfinds.web.app import shared_searches_for, with_shared_searches

    database = PostgresStore("postgresql://user:password@127.0.0.1:1/none")
    live = with_shared_searches(real_services, shared_searches_for(database))
    local = with_shared_searches(real_services, shared_searches_for(MemoryStore()))

    def fake(label, budget=None, log=None):
        raise AssertionError("not called")

    assert isinstance(live, partial)
    assert isinstance(live.keywords["shared_searches"], SharedSearches)
    assert local is real_services
    assert with_shared_searches(fake, shared_searches_for(database)) is fake  # fakes stay


class RecordingTable(FakeTable):
    def __init__(self, fail: bool = False):
        super().__init__(fail)
        self.queries: list[str] = []

    def run(self, query, values: tuple) -> list[tuple]:
        self.queries.append(query)
        return super().run(query, values)


OLD_ROWS = "DELETE FROM search_cache WHERE saved_at < now() - interval '1 day'"


def test_results_over_a_day_old_are_deleted_after_each_save():
    table = RecordingTable()

    SharedSearches(table).save("key", {"results": []})

    assert table.queries[0].startswith("INSERT") and table.queries[-1] == OLD_ROWS


def test_a_failed_cleanup_is_only_logged(caplog):
    SharedSearches(FakeTable(fail=True)).forget_old()

    assert "Couldn't delete old shared searches" in caplog.text


def test_the_server_deletes_old_results_when_it_starts(monkeypatch):
    # Audit, 2026-11-20: only a new search deleted them, so with no searches for a while
    # they stayed well past the day Privacy and Terms promises.
    started = threading.Event()
    monkeypatch.setattr(SharedSearches, "forget_old", lambda self: started.set())

    create_app(
        usage=Usage(PostgresStore("postgresql://localhost/nothing"), lambda: None),
        sign_in=SignIn(None),
        salt="s",
    )

    assert started.wait(timeout=5)
