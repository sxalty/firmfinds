"""Where the app keeps things. With a database, everything goes there; if one line chose
memory by mistake, saving would look fine until Render's next restart wiped it. No database
is reached: PostgresStore only connects on first use."""

import pytest

from firmfinds.accounts.briefs import MemoryBriefs, PostgresBriefs
from firmfinds.accounts.prep_packs import MemoryPacks, PostgresPacks
from firmfinds.accounts.settings import MemorySettings, PostgresSettings
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, PostgresStore, Usage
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

    server = build(store).state.server

    for name, kind in (
        ("briefs", PostgresBriefs),
        ("shared_links", PostgresLinks),
        ("run_stats", PostgresRunStats),
        ("preferences", PostgresSettings),
        ("packs", PostgresPacks),
    ):
        kept = getattr(server, name)
        assert isinstance(kept, kind), name
        assert kept.store is store, name
    assert handed == {"known_websites": [store], "shared_searches": [store]}


def test_without_a_database_everything_is_kept_in_memory(built):
    build, handed = built

    server = build(MemoryStore()).state.server

    for name, kind in (
        ("briefs", MemoryBriefs),
        ("shared_links", MemoryLinks),
        ("run_stats", MemoryRunStats),
        ("preferences", MemorySettings),
        ("packs", MemoryPacks),
    ):
        assert isinstance(getattr(server, name), kind), name
    assert handed == {"known_websites": [], "shared_searches": []}
