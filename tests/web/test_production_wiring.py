"""Where the app keeps things. With a database, everything goes there; if one line chose
memory by mistake, saving would look fine until Render's next restart wiped it. No database
is reached: PostgresStore only connects on first use."""

import pytest

from firmfinds.accounts.briefs import MemoryBriefs, PostgresBriefs
from firmfinds.accounts.saved_items import COMPANIES, JOBS, MemorySaved, PostgresSaved
from firmfinds.accounts.settings import MemorySettings, PostgresSettings
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, PostgresStore, Usage
from firmfinds.research.reports import MemoryReports, PostgresReports
from firmfinds.research.run_stats import MemoryRunStats, PostgresRunStats
from firmfinds.research.shared_links import MemoryLinks, PostgresLinks
from firmfinds.web import app as web_app


@pytest.fixture
def built(monkeypatch):
    """A function building the app on a store, and the stores handed to the two helpers
    that would otherwise open a connection or be hidden inside the search services."""
    handed: dict[str, list] = {"known_websites": [], "shared_searches": []}
    monkeypatch.setattr(web_app, "KnownWebsites", handed["known_websites"].append)
    monkeypatch.setattr(web_app, "SharedSearches", handed["shared_searches"].append)

    def build(store):
        usage = Usage(store, lambda: None)
        return web_app.create_app(
            usage=usage, sign_in=SignIn(None), salt="test-salt", admin_user_ids=set()
        )

    return build, handed


def test_with_a_database_everything_is_kept_in_it(built):
    build, handed = built
    store = PostgresStore("postgresql://never-connected.invalid/firmfinds")

    state = build(store).state

    for name, kind in (
        ("briefs", PostgresBriefs),
        ("shared_links", PostgresLinks),
        ("run_stats", PostgresRunStats),
        ("reports", PostgresReports),
        ("preferences", PostgresSettings),
        ("saved_jobs", PostgresSaved),
        ("saved_companies", PostgresSaved),
    ):
        kept = getattr(state, name)
        assert isinstance(kept, kind), name
        assert kept.store is store, name
    assert state.saved_jobs.kind is JOBS and state.saved_companies.kind is COMPANIES
    assert handed == {"known_websites": [store], "shared_searches": [store]}


def test_without_a_database_everything_is_kept_in_memory(built):
    build, handed = built

    state = build(MemoryStore()).state

    for name, kind in (
        ("briefs", MemoryBriefs),
        ("shared_links", MemoryLinks),
        ("run_stats", MemoryRunStats),
        ("reports", MemoryReports),
        ("preferences", MemorySettings),
        ("saved_jobs", MemorySaved),
        ("saved_companies", MemorySaved),
    ):
        assert isinstance(getattr(state, name), kind), name
    assert handed == {"known_websites": [], "shared_searches": []}
