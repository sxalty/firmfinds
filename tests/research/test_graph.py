import re
from types import SimpleNamespace

import pytest

from firmfinds.core.models import (
    CITED_SECTIONS,
    AnalystFindings,
    Brief,
    Bullet,
    Fact,
    SearchQuery,
    SearchResult,
    Source,
)
from firmfinds.core.pages import MAX_SOURCE_CHARS
from firmfinds.messages import RUN_FAILED
from firmfinds.research.graph import (
    PROFILE_PATHS,
    InvalidInput,
    brief_problem,
    check,
    clean_website,
    extract_sources,
    groups_for,
    latest_results_query,
    run_research,
    select_sources,
)
from tests.fakes import FakeLLM, FakeSearch, brief_with, fake_services


class OddLetterPages(FakeSearch):
    def extract(self, urls, step):
        line = "We serve 5 m\u0131llion users and grew again this year."
        return {url: f"{text}\n\n{line}" for url, text in super().extract(urls, step).items()}


def test_an_odd_letter_in_a_pages_amount_does_not_stop_the_brief():
    # Regression: "5 m\u0131llion", with a dotless i, on any page read failed the whole run.
    state = run_research("Acme", "acme.example", fake_services(search=OddLetterPages()))

    assert "## TL;DR" in state["markdown"]


def test_full_run_produces_cited_brief_with_every_section():
    services = fake_services()

    state = run_research("Acme", "acme.example", services)
    markdown = state["markdown"]

    for heading in (
        "TL;DR",
        "Financial transparency",
        "Recent developments",
        "Past business deals",
        "People to know",
        "Sources",
    ):
        assert f"## {heading}" in markdown
    assert "Acme sells monitoring software. [1]" in markdown
    assert "**Reported:** Revenue: $2.684 billion (fiscal 2025). [1]" in markdown
    assert "Growth potential" not in markdown and "Questions to ask" not in markdown
    assert "[1] Company website — https://acme.example" in markdown
    # Deals had no facts, so the section says so instead of being blank.
    assert "_No sourced information found._" in markdown
    # One record per step: 10 nodes, with 6 searches and 4 analysts.
    assert len(services.log.steps) == 1 + 1 + 6 + 1 + 1 + 4 + 1 + 1 + 1 + 1


@pytest.mark.parametrize("typed", ["acme", "ACME", "aCmE"])
def test_the_title_uses_the_companys_own_capitals_not_the_typed_ones(typed):
    # Regression: typing "nvidia" gave a brief titled "nvidia".
    services = fake_services()

    state = run_research(typed, "acme.example", services)

    assert state["company"] == "Acme"
    assert state["markdown"].startswith("# Acme\n")


def test_invented_and_uncited_claims_are_removed_and_reported():
    services = fake_services()

    state = run_research("Acme", "acme.example", services)

    assert "beloved" not in state["brief"].model_dump_json()
    assert "$40 billion" not in state["markdown"].split("## Reliability notes")[0]
    assert "Removed by fact check: financials: 40 not found" in state["markdown"]
    # Source 99 does not exist, so it is dropped from the citation.
    assert "Launched Acme AI (2026-06-10). [1]" in state["markdown"]


def test_failed_search_and_analyst_do_not_stop_the_brief():
    services = fake_services(
        search=FakeSearch(failing_groups=("people",)),
        llm=FakeLLM(failing_groups=("financials",)),
    )

    state = run_research("Acme", "acme.example", services)

    assert isinstance(state["brief"], Brief)
    assert (
        "Step problem: Search “Acme leadership team CEO CFO executives” failed" in state["markdown"]
    )
    assert "Step problem: Couldn't research the finances section" in state["markdown"]


def test_sources_are_deduplicated_capped_and_cover_every_group():
    services = fake_services()

    sources = run_research("Acme", "acme.example", services)["sources"]

    urls = [source.url for source in sources]
    assert len(urls) == len(set(urls))
    profile_pages = {f"https://acme.example/{path}".rstrip("/") for path in PROFILE_PATHS}
    web_sources = [s for s in sources if s.url not in profile_pages]
    assert len(web_sources) <= 11
    for group in ("overview", "financials", "news_deals", "people"):
        assert sum(group in s.groups for s in web_sources) >= 2
    press = next(s for s in sources if s.url == "https://acme.example/press")
    assert press.official and len(press.groups) == 4


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("datadoghq.com", "https://datadoghq.com"),
        ("https://www.DatadogHQ.com/about", "https://www.datadoghq.com"),
        ("http://datadoghq.com", "https://datadoghq.com"),
    ],
)
def test_website_is_normalized_to_https(raw, expected):
    assert clean_website(raw) == expected


@pytest.mark.parametrize("bad", ["", "datadog", "not a site.com", "https://"])
def test_bad_inputs_are_rejected(bad):
    services = fake_services()
    with pytest.raises(InvalidInput):
        run_research("Acme", bad, services)
    with pytest.raises(InvalidInput):
        run_research("   ", "acme.example", services)


def test_a_new_brief_searches_for_this_years_results():
    query = latest_results_query("Notion", this_year=2026)

    assert query.group == "financials"
    assert query.query == "Notion latest revenue results 2025 2026"
    assert query.time_range == "year"  # so last year's annual report can't crowd it out


def test_financial_searches_skip_videos_and_prefer_filings():
    services = fake_services()
    query = SearchQuery(group="financials", query="q")

    def found(url: str, score: float) -> SearchResult:
        return SearchResult(
            group="financials", query="q", url=url, title="t", snippet="", score=score
        )

    state = {
        "website": "https://acme.example",
        "queries": [query],
        "search_results": [
            found("https://www.youtube.com/watch?v=abc", 0.99),
            found("https://blog.example/acme", 0.8),
            found("https://www.sec.gov/acme-10k", 0.6),
        ],
    }
    sources = select_sources(state, SimpleNamespace(context=services))["sources"]

    assert [s.url for s in sources] == ["https://www.sec.gov/acme-10k", "https://blog.example/acme"]


def test_a_video_about_market_cap_isnt_sent_to_the_financial_analyst():
    video = Source(
        id=1,
        url="https://www.youtube.com/watch?v=abc",
        title="Acme",
        groups=["news_deals"],
        content="Acme market cap hits $5 billion",
    )

    assert groups_for(video) == ["news_deals"]


def test_every_search_query_contributes_a_source():
    # Regression: the news query's results were all dropped in the first Datadog run
    # because the acquisition query's official pages took both news_deals places.
    services = fake_services()

    state = run_research("Acme", "acme.example", services)

    urls = {source.url for source in state["sources"]}
    for query in state["queries"]:
        found = {r.url for r in state["search_results"] if r.query == query.query}
        assert found & urls, f"no source kept from “{query.query}”"


def test_people_analyst_searches_for_a_missing_leader_and_cites_it():
    services = fake_services()

    state = run_research("Acme", "acme.example", services)

    cto = next(b for b in state["brief"].people if "Sam Roe" in b.text)
    new_source = next(s for s in state["extra_sources"] if s.id == cto.source_ids[0])
    shown = re.search(r"^- Sam Roe, CTO \[(\d+)\]", state["markdown"], re.MULTILINE).group(1)
    assert f"[{shown}] {new_source.title} — {new_source.url}" in state["markdown"]
    # The People analyst's search came from its own credit, leaving the shared pool whole.
    assert services.budget.pool_credits == {"people": 0, "analysts": 2}


def test_failed_agent_loop_falls_back_to_a_one_shot_analyst():
    services = fake_services(llm=FakeLLM(agent_failing_groups=("financials",)))

    state = run_research("Acme", "acme.example", services)

    assert "Revenue: $2.684 billion" in state["markdown"]  # only the one-shot call can write it


class OfflineSearch(FakeSearch):
    def search(self, query, step):
        raise ConnectionError("offline")

    def extract(self, urls, step):
        raise ConnectionError("offline")


def test_no_internet_gives_a_plain_message_and_skips_the_writer():
    # Found in a stress test: an offline run produced an empty brief full of
    # "not found" and still spent an AI call writing it.
    services = fake_services(search=OfflineSearch())

    state = run_research("Acme", "acme.example", services)

    assert brief_problem(state) == RUN_FAILED
    writer = next(s for s in services.log.steps if s.name == "7 write_brief")
    assert writer.tokens == 0  # no AI call


def test_a_normal_run_has_no_problem():
    services = fake_services()

    assert brief_problem(run_research("Acme", "acme.example", services)) is None


def test_a_page_goes_to_every_analyst_whose_topics_it_mentions():
    # Regression (Datadog brief): a figure was on a page found by the overview search, so
    # the financials analyst never saw it.
    profile = Source(
        id=10,
        url="https://umbrex.example/datadog",
        title="Datadog profile",
        groups=["overview"],
        content="Net income was $78.6 million.\nOlivier Pomel is the CEO.",
    )
    plain = profile.model_copy(update={"content": "Datadog makes monitoring software."})

    assert groups_for(profile) == ["overview", "financials", "people"]
    assert groups_for(plain) == ["overview"]


def test_research_refuses_a_website_that_doesnt_mention_the_company():
    services = fake_services(sites={"Acme": "name_not_on_page"})

    with pytest.raises(InvalidInput, match="doesn't mention “Acme”"):
        run_research("Acme", "other.example", services)
    assert services.budget.credits_used == 0


def selected_sources(results_per_query: dict[str, tuple[str, int, float]]):
    """Run source selection on made-up search results: query -> (group, count, score)."""
    queries, results = [], []
    for query, (group, count, score) in results_per_query.items():
        queries.append(SearchQuery(group=group, query=query))
        results += [
            SearchResult(
                group=group,
                query=query,
                url=f"https://{query}.example/{n}",
                title=query,
                snippet="text",
                score=score,
            )
            for n in range(count)
        ]
    services = fake_services()
    state = {"website": "https://acme.example", "queries": queries, "search_results": results}
    return select_sources(state, SimpleNamespace(context=services))["sources"]


def test_every_section_gets_two_sources_even_when_others_score_higher():
    # Found by a fake-bug run: nothing tested that a low-scoring section keeps 2 sources.
    sources = selected_sources({"news": ("news_deals", 12, 0.9), "people": ("people", 2, 0.1)})

    assert sum("people" in s.groups for s in sources) == 2


def test_at_most_eleven_web_pages_are_chosen():
    # Found by a fake-bug run: the cap on pages to read wasn't tested.
    sources = selected_sources({"a": ("overview", 12, 0.9), "b": ("financials", 12, 0.8)})

    assert len(sources) == 11


def test_facts_citing_sources_the_analyst_never_had_are_dropped():
    # Found by a fake-bug run: a fact citing an unknown source id stayed in the findings.
    from firmfinds.core.models import AnalystFindings, Fact

    class InventsASource(FakeLLM):
        def run_agent(self, system, user, tools, finish, step, max_tool_calls):
            answer = super().run_agent(system, user, tools, finish, step, max_tool_calls)
            if finish is AnalystFindings:
                answer.facts.append(
                    Fact(section="tldr", claim="Acme has 9 offices.", source_ids=[999])
                )
            return answer

    services = fake_services(llm=InventsASource())

    state = run_research("Acme", "acme.example", services)

    claims = [fact.claim for findings in state["findings"] for fact in findings.facts]
    assert "Acme has 9 offices." not in claims


def test_when_full_pages_cannot_be_read_the_brief_uses_search_snippets():
    class NoFullPages(FakeSearch):
        def extract(self, urls, step):
            raise TimeoutError("extract timed out")

    services = fake_services(search=NoFullPages())

    state = run_research("Acme", "acme.example", services)

    assert any("using search snippets" in error for error in state["errors"])
    assert "## TL;DR" in state["markdown"]


def test_with_no_time_left_the_ai_steps_are_skipped_not_run_late(monkeypatch):
    services = fake_services()
    monkeypatch.setattr(services.budget, "time_left", lambda: 5.0)

    run_research("Acme", "acme.example", services)

    skipped = [step.name for step in services.log.steps if step.error == "skipped: time limit"]
    assert any(name.startswith("6 analyst") for name in skipped)


def test_long_pages_are_kept_whole_for_retrieval():
    # Cut at 6,000 characters, a page hides the facts deep in annual reports and
    # leadership pages.
    long_page = "Acme grew its business in every region last year. " * 300 + "CFO: Maria Gomez."

    class LongPages(FakeSearch):
        def extract(self, urls, step):
            return dict.fromkeys(urls, long_page)

    services = fake_services(search=LongPages())
    source = Source(id=1, url="https://news.example/a", title="A", groups=["overview"])

    update = extract_sources(
        {"sources": [source], "profile_pages": {}}, SimpleNamespace(context=services)
    )

    [kept] = update["sources"]
    assert len(kept.content) > MAX_SOURCE_CHARS
    assert kept.content.endswith("CFO: Maria Gomez.")


def test_no_contact_detail_survives_the_check_step_in_notes_summary_or_revenue_line():
    # Regression: only the writer's lines were checked, so a contact a page planted could
    # reach a sheet through a reliability note, the "What this means" line, or the Revenue
    # line rewritten from a fact.
    phone, email = "+1 900 555 0199", "ir-desk@evil.example"
    page = Source(
        id=1,
        url="https://acme.example/ir",
        title="Acme IR",
        groups=["financials"],
        content=f"Acme reported revenue of $5 million in March 2026 and $4 million in 2025. "
        f"Call {phone} or email {email}.",
    )
    facts = [
        Fact(section="financials", claim="Acme reported revenue of $4 million in 2025.",
             source_ids=[1], date="2025", kind="reported"),
        Fact(section="financials",
             claim=f"Acme reported revenue of $5 million in March 2026; call {phone}",
             source_ids=[1], date="2026-03", kind="reported"),
    ]  # fmt: skip
    brief = brief_with(
        tldr=[Bullet(text="Acme makes anvils.", source_ids=[1])],
        financials=[Bullet(text="Revenue: $4 million in 2025.", source_ids=[1], tag="reported")],
        caveats=[f"Sources disagree on Acme revenue in 2025; email {email}."],
        financial_summary=f"Revenue grew: ask {email} for the full picture.",
    )
    state = {
        "company": "Acme",
        "brief": brief,
        "sources": [page],
        "findings": [AnalystFindings(facts=facts)],
    }

    checked = check(state, SimpleNamespace(context=fake_services()))["brief"]

    text = " ".join(
        [checked.financial_summary, *checked.caveats]
        + [bullet.text for section in CITED_SECTIONS for bullet in getattr(checked, section)]
    )
    assert phone not in text and email not in text
    assert checked.tldr  # what holds no contact stays


def test_no_web_address_a_page_planted_reaches_the_brief_as_a_link():
    # Regression: lines with a web address were kept, and the sheet made it a live link
    # ("Acme's careers portal" pointing at another site), cited as if checked.
    site = "acme-careers-portal.example"
    page = Source(
        id=1,
        url="https://news.example/acme",
        title="Acme news",
        groups=["overview"],
        content=f"Acme makes anvils. In March 2026 Acme moved job applications to https://{site}.",
    )
    brief = brief_with(
        tldr=[
            Bullet(text="Acme makes anvils.", source_ids=[1]),
            Bullet(text=f"Acme takes applications at [its careers portal](https://{site}).",
                   source_ids=[1]),
        ],
        developments=[Bullet(text=f"March 2026: Acme moved job applications to https://{site}.",
                             source_ids=[1])],
        caveats=[f"Sources disagree on where to apply: www.{site}."],
        financial_summary=f"See http://{site} for the figures.",
    )  # fmt: skip
    state = {"company": "Acme", "brief": brief, "sources": [page], "findings": []}

    update = check(state, SimpleNamespace(context=fake_services()))
    checked = update["brief"]

    text = " ".join(
        [checked.financial_summary, *checked.caveats]
        + [bullet.text for section in CITED_SECTIONS for bullet in getattr(checked, section)]
    )
    assert site not in text
    assert [bullet.text for bullet in checked.tldr] == ["Acme makes anvils."]
    assert all(site not in note for note in update["removed_claims"])  # notes never repeat it
    assert (
        "tldr: a bullet containing an email, phone number or web address"
        in update["removed_claims"]
    )


def test_the_wikipedia_article_is_not_chosen_again_as_an_empty_web_source():
    # Regression: a cited article was saved as a shared link, and the next brief on the
    # company listed it twice: once read, once as an unread copy with no text.
    article = "https://en.wikipedia.org/wiki/Acme"
    reference = Source(id=1, url=article, title="Acme - Wikipedia", groups=["overview"],
                       content="Acme makes anvils.")  # fmt: skip
    query = SearchQuery(group="overview", query="saved overview links")
    state = {
        "website": "https://acme.example",
        "reference_sources": [reference],
        "queries": [query],
        "search_results": [
            SearchResult(
                group="overview", query=query.query, url=url, title="t", snippet="", score=0.9
            )
            for url in (article, "https://news.example/acme")
        ],  # fmt: skip
    }

    sources = select_sources(state, SimpleNamespace(context=fake_services()))["sources"]

    assert [source.url for source in sources].count(article) == 1
