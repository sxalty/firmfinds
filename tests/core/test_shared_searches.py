"""Search results kept in the database survive the server's disk being wiped (Render's free
server sleeping), and a database problem never stops a search."""

import json
from functools import partial

import pytest

from firmfinds.core.budget import Budget
from firmfinds.core.models import SearchQuery
from firmfinds.core.run_log import StepRecord
from firmfinds.core.search import TavilyService
from firmfinds.core.shared_searches import SharedSearches
from tests.core.test_services import FakeClient


class FakeTable:
    """The search_cache table in memory: the SQL is checked against Supabase separately
    (test_shared_searches_postgres.py)."""

    def __init__(self, fail: bool = False):
        self.rows: dict[str, dict] = {}
        self.fail = fail

    def run(self, query, values: tuple) -> list[tuple]:
        if self.fail:
            raise ConnectionError("database unreachable")
        if query.startswith("SELECT"):
            key = values[0]
            return [(self.rows[key],)] if key in self.rows else []
        if query.startswith("INSERT"):
            self.rows[values[0]] = json.loads(values[1])
        return []


QUERY = SearchQuery(group="news_deals", query="Acme news", topic="news", time_range="year")


def step() -> StepRecord:
    return StepRecord(name="test", started_at="", input="")


def server(tmp_path, client: FakeClient, table: FakeTable, disk: str) -> TavilyService:
    """One server's Tavily service: its own disk folder, the shared table."""
    service = TavilyService("tvly-test", Budget(), tmp_path / disk, shared=SharedSearches(table))
    service.client = client
    return service


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def test_a_search_is_free_after_the_disk_is_wiped(tmp_path):
    """Manual check: research a company, let the server sleep, research it again."""
    client, table = FakeClient(), FakeTable()
    before_sleep = server(tmp_path, client, table, "disk-before")
    after_sleep = server(tmp_path, client, table, "disk-after")  # an empty disk

    first, second = step(), step()
    before_sleep.search(QUERY, first)
    results = after_sleep.search(QUERY, second)

    assert client.calls == 1
    assert (first.credits, second.credits, second.cache_hits) == (1, 0, 1)
    assert after_sleep.budget.credits_used == 0
    assert results[0].url == "https://a.example"


def test_a_shared_result_is_also_kept_on_disk(tmp_path):
    client, table = FakeClient(), FakeTable()
    server(tmp_path, client, table, "disk-a").search(QUERY, step())
    later = server(tmp_path, client, table, "disk-b")
    later.search(QUERY, step())
    table.rows.clear()  # the database row is gone, the disk copy isn't

    again = step()
    later.search(QUERY, again)

    assert client.calls == 1
    assert again.cache_hits == 1


def test_a_database_problem_still_searches(tmp_path):
    client = FakeClient()
    service = server(tmp_path, client, FakeTable(fail=True), "disk")

    first = step()
    results = service.search(QUERY, first)

    assert client.calls == 1
    assert first.credits == 1
    assert results[0].url == "https://a.example"


def test_different_settings_are_different_searches(tmp_path):
    client, table = FakeClient(), FakeTable()
    server(tmp_path, client, table, "disk-a").search(QUERY, step())

    other = QUERY.model_copy(update={"time_range": None, "topic": "general"})
    server(tmp_path, client, table, "disk-b").search(other, step())

    assert client.calls == 2


def test_only_the_live_site_keeps_searches_in_the_database():
    from firmfinds.accounts.usage import MemoryStore, PostgresStore
    from firmfinds.services import real_services
    from firmfinds.web.app import with_shared_searches

    database = PostgresStore("postgresql://user:password@127.0.0.1:1/none")
    live = with_shared_searches(real_services, database)
    local = with_shared_searches(real_services, MemoryStore())

    def fake(label, budget=None, log=None):
        raise AssertionError("not called")

    assert isinstance(live, partial)
    assert isinstance(live.keywords["shared_searches"], SharedSearches)
    assert local is real_services
    assert with_shared_searches(fake, database) is fake  # tests' fakes are left alone
