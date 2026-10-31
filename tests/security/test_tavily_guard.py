"""The test suite can never spend the live app's Tavily credits (tests/conftest.py)."""

import pytest

from firmfinds.accounts.usage import TavilyCreditsLeft
from firmfinds.core.budget import Budget
from firmfinds.core.models import SearchQuery
from firmfinds.core.run_log import StepRecord
from firmfinds.core.search import TavilyService
from tests import conftest


@pytest.fixture
def guard_trips():
    """The trips this test causes on purpose, removed so the run still passes."""
    before = len(conftest.TAVILY_CALLS)
    yield lambda: conftest.TAVILY_CALLS[before:]
    del conftest.TAVILY_CALLS[before:]


def test_a_real_tavily_search_is_refused(tmp_path, guard_trips, monkeypatch):
    monkeypatch.setattr("firmfinds.core.search.time.sleep", lambda _: None)  # no retry waits
    service = TavilyService("tvly-not-a-real-key", Budget(), cache_dir=tmp_path)

    with pytest.raises(conftest.TavilyCalled):
        service.search(
            SearchQuery(group="overview", query="Acme"),
            StepRecord(name="t", started_at="", input=""),
        )

    assert guard_trips()


def test_a_swallowed_call_is_still_recorded(guard_trips):
    assert TavilyCreditsLeft("tvly-not-a-real-key")() is None  # the counter hides errors
    assert guard_trips() == ["api.tavily.com"]
