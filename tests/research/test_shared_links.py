"""Everyone's useful links: reused for a month, then replaced (research/shared_links.py)."""

from datetime import UTC, datetime, timedelta

from firmfinds.core.models import SearchResult, Source
from firmfinds.research.graph import build_research_graph, latest_results_query, research_input
from firmfinds.research.shared_links import (
    MAX_LINKS_PER_GROUP,
    MemoryLinks,
    fresh_links,
    useful_links,
)
from tests.fakes import FakeSearch, fake_services

NOW = datetime(2026, 11, 1, tzinfo=UTC)


def link(group="people", url="https://acme.example/team") -> SearchResult:
    return SearchResult(group=group, query="saved", url=url, title="Team", snippet="", score=1)


def test_links_are_reused_for_a_month_then_not():
    store = MemoryLinks(clock=lambda: NOW)
    store.save("Acme", "https://www.acme.example", [link()])

    assert fresh_links(store, "acme ", "https://acme.example/", NOW + timedelta(days=29))
    assert fresh_links(store, "ACME", "acme.example", NOW)
    assert fresh_links(store, "Acme", "https://acme.example", NOW + timedelta(days=31)) == []
    assert fresh_links(store, "Acme", "https://other.example", NOW) == []  # another company


def test_the_cited_pages_are_saved_by_group_but_not_the_companys_own_pages():
    sources = [
        Source(id=1, url="https://acme.example", title="Company website", groups=["people"]),
        Source(id=2, url="https://press.example/a", title="A", groups=["financials", "news_deals"]),
        Source(id=3, url="https://press.example/b", title="B", groups=["people"]),  # not cited
    ] + [
        Source(id=10 + n, url=f"https://wiki.example/{n}", title="W", groups=["overview"])
        for n in range(MAX_LINKS_PER_GROUP + 2)
    ]
    state = {
        "company": "Acme",
        "website": "https://acme.example",
        "profile_pages": {"https://acme.example": "home"},
        "sources": sources,
        "display_numbers": {s.id: n for n, s in enumerate(sources) if s.id != 3},
    }

    links = useful_links(state)

    assert [(x.group, x.url) for x in links if x.group != "overview"] == [
        ("financials", "https://press.example/a")  # news_deals is always searched fresh
    ]
    assert sum(x.group == "overview" for x in links) == MAX_LINKS_PER_GROUP


def test_a_brief_with_saved_links_searches_only_the_news_and_latest_results(tmp_path):
    search = FakeSearch()
    services, _ = fake_services(tmp_path, search=search)
    start = research_input("Acme", "acme.example")
    start["shared_links"] = [
        link("overview", "https://wiki.example/acme"),
        link("financials", "https://press.example/results"),
        link("people", "https://acme.example/leadership"),
    ]

    state = build_research_graph().invoke(start, context=services)

    # Planned searches: only news, deals and latest results. (The fake people analyst may
    # still look a title up with its own tool, as real ones do, from their small credit pool.)
    assert {
        "Acme news",
        "Acme acquisition partnership deal",
        latest_results_query("Acme").query,
    } <= set(search.queries)
    for skipped in (
        "Acme company products customers business model",
        "Acme annual revenue net income fiscal year results",
        "Acme funding round valuation market cap",
        "Acme leadership team CEO CFO executives",
        "Acme partnerships sales contact email phone",
        "Acme partners email partner program contact",
    ):
        assert skipped not in search.queries
    assert "https://press.example/results" in [s.url for s in state["sources"]]
    assert state["markdown"]
