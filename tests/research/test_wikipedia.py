"""The company's Wikipedia article: found only when Wikidata's official website matches,
and given to the overview analyst only (2026-11-03). No network: a fake API."""

from firmfinds.research.graph import build_research_graph, research_input
from firmfinds.research.wikipedia import Article, find_article
from tests.fakes import FakeSearch, fake_services

ARTICLE = (
    "Acme is an American software company that makes monitoring tools. Its CEO is Jane Doe"
    " and its revenue was $2 billion in 2025, after an acquisition and a funding round. "
) * 10


def fake_api(items: list[tuple[str, str, str | None]], extract: str = ARTICLE):
    """Wikidata and Wikipedia's answers for items given as (id, official website,
    English article title or None)."""

    def fetch(url: str):
        if "wbsearchentities" in url:
            return {"search": [{"id": item_id} for item_id, _, _ in items]}
        if "wbgetentities" in url:
            return {
                "entities": {
                    item_id: {
                        "claims": {"P856": [{"mainsnak": {"datavalue": {"value": site}}}]},
                        "sitelinks": {"enwiki": {"title": title}} if title else {},
                    }
                    for item_id, site, title in items
                }
            }
        return {"query": {"pages": {"1": {"extract": extract}}}}

    return fetch


def test_the_article_of_the_company_at_this_website_is_found():
    fetch = fake_api(
        [
            ("Q1", "http://www.meta.gov.co/", "Meta Department"),
            ("Q2", "https://www.meta.com/", "Meta Platforms"),
        ]
    )

    article = find_article("Meta", "https://meta.com", fetch)

    assert article is not None
    assert article.title == "Wikipedia: Meta Platforms"
    assert article.url == "https://en.wikipedia.org/wiki/Meta_Platforms"


def test_a_same_name_organization_elsewhere_is_never_used():
    fetch = fake_api([("Q1", "https://www.vng.de", "VNG AG")])

    assert find_article("VNG", "https://vng.com.vn", fetch) is None


def test_no_item_no_article_or_a_stub_gives_nothing():
    assert find_article("Zalo", "https://zalo.me", fake_api([])) is None
    assert (
        find_article("Acme", "acme.example", fake_api([("Q1", "https://acme.example", None)]))
        is None
    )
    stub = fake_api([("Q1", "https://acme.example", "Acme")], extract="Acme is a company.")
    assert find_article("Acme", "acme.example", stub) is None


def brief(tmp_path, find, skip_overview=False):
    search = FakeSearch()
    services, _ = fake_services(tmp_path, search=search)
    services.find_article = find
    services.article_replaces_overview_search = skip_overview
    state = build_research_graph().invoke(research_input("Acme", "acme.example"), context=services)
    assert state["markdown"]
    return state, search


WIKI = Article(title="Wikipedia: Acme", url="https://en.wikipedia.org/wiki/Acme", text=ARTICLE)


def test_the_article_goes_to_the_overview_only_and_is_not_read_again(tmp_path):
    state, _ = brief(tmp_path, lambda company, website: WIKI)

    [source] = [s for s in state["sources"] if s.url == WIKI.url]
    assert source.groups == ["overview"]  # even though it mentions what other groups read
    assert source.title == "Wikipedia: Acme"


def test_the_overview_search_is_skipped_only_when_asked_and_an_article_exists(tmp_path):
    overview = "Acme company products customers business model"

    _, kept = brief(tmp_path / "a", lambda company, website: WIKI)
    _, skipped = brief(tmp_path / "b", lambda company, website: WIKI, skip_overview=True)
    _, no_article = brief(tmp_path / "c", lambda company, website: None, skip_overview=True)

    assert overview in kept.queries
    assert overview not in skipped.queries
    assert overview in no_article.queries


def test_a_failed_lookup_never_stops_a_brief(tmp_path):
    def broken(company, website):
        raise TimeoutError("wikidata timed out")

    state, search = brief(tmp_path, broken, skip_overview=True)

    assert not state.get("reference_sources")
    assert "Acme company products customers business model" in search.queries
