import json
import re
from types import SimpleNamespace

import pytest

from firmfinds.core.models import Brief, Gap, SearchQuery, SearchResult, Source
from firmfinds.core.pages import MAX_SOURCE_CHARS
from firmfinds.research.graph import (
    NO_SOURCES,
    PROFILE_PATHS,
    InvalidInput,
    brief_problem,
    clean_website,
    extract_sources,
    groups_for,
    is_official,
    latest_results_query,
    run_research,
    select_sources,
    settle_verdict,
)
from firmfinds.research.render import render_review
from tests.fakes import FakeLLM, FakeSearch, fake_review, fake_services


def test_full_run_produces_cited_brief_with_every_section(tmp_path):
    services, printed = fake_services(tmp_path)

    state = run_research("Acme", "acme.example", services)
    markdown = state["markdown"]

    for heading in (
        "TL;DR",
        "Financial transparency",
        "Recent developments",
        "Past business deals",
        "Growth potential",
        "People to know",
        "Questions to ask",
        "Sources",
    ):
        assert f"## {heading}" in markdown
    assert "Acme sells monitoring software. [1]" in markdown
    assert "**Reported:** Revenue: $2.684 billion (fiscal 2025). [1]" in markdown
    assert "**Not found in sources:** Funding" in markdown
    assert "**Analysis:** AI products could expand the market." in markdown
    assert "[1] Company website — https://acme.example" in markdown
    # Deals had no facts, so the section says so instead of being blank.
    assert "_No sourced information found._" in markdown
    # One line per step was printed: 11 nodes, with 8 searches and 4 analysts.
    assert len(printed) == 1 + 1 + 9 + 1 + 1 + 4 + 1 + 1 + 1 + 1 + 1


@pytest.mark.parametrize("typed", ["acme", "ACME", "aCmE"])
def test_the_title_uses_the_companys_own_capitals_not_the_typed_ones(tmp_path, typed):
    # 2026-11-15: typing "nvidia" gave a brief titled "nvidia".
    services, _ = fake_services(tmp_path)

    state = run_research(typed, "acme.example", services)

    assert state["company"] == "Acme"
    assert state["markdown"].startswith("# Acme\n")


def test_invented_and_uncited_claims_are_removed_and_reported(tmp_path):
    services, _ = fake_services(tmp_path)

    state = run_research("Acme", "acme.example", services)

    assert "beloved" not in state["brief"].model_dump_json()
    assert "$40 billion" not in state["markdown"].split("## Reliability notes")[0]
    assert "Removed by fact check: financials: 40 not found" in state["markdown"]
    # Source 99 does not exist, so it is dropped from the citation.
    assert "Launched Acme AI (2026-06-10). [1]" in state["markdown"]


def test_failed_search_and_analyst_do_not_stop_the_brief(tmp_path):
    services, _ = fake_services(
        tmp_path,
        search=FakeSearch(failing_groups=("people",)),
        llm=FakeLLM(failing_groups=("financials",)),
    )

    state = run_research("Acme", "acme.example", services)

    assert isinstance(state["brief"], Brief)
    assert (
        "Step problem: Search “Acme leadership team CEO CFO executives” failed" in state["markdown"]
    )
    assert "Step problem: Couldn't research the finances section" in state["markdown"]


def test_sources_are_deduplicated_capped_and_cover_every_group(tmp_path):
    services, _ = fake_services(tmp_path)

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


def test_run_log_is_saved_with_each_steps_details(tmp_path):
    services, _ = fake_services(tmp_path)
    state = run_research("Acme", "acme.example", services)

    log_path = services.log.save(services.budget, {"brief.md": state["markdown"]})

    log = json.loads(log_path.read_text())
    names = [step["name"] for step in log["steps"]]
    assert names[0] == "1 fetch_profile" and names[-1] == "11 expert_review"
    analyst_step = next(s for s in log["steps"] if s["name"] == "6 analyst (overview)")
    assert analyst_step["llm_calls"] == 1 and analyst_step["tokens"] == 100
    assert log_path.with_name(log_path.stem + "_brief.md").exists()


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
def test_bad_inputs_are_rejected(bad, tmp_path):
    services, _ = fake_services(tmp_path)
    with pytest.raises(InvalidInput):
        run_research("Acme", bad, services)
    with pytest.raises(InvalidInput):
        run_research("   ", "acme.example", services)


def test_a_new_brief_searches_for_this_years_results():
    query = latest_results_query("Notion", this_year=2026)

    assert query.group == "financials"
    assert query.query == "Notion latest revenue results 2025 2026"
    assert query.time_range == "year"  # so last year's annual report can't crowd it out


def test_financial_searches_skip_videos_and_prefer_filings(tmp_path):
    services, _ = fake_services(tmp_path)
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


def test_every_search_query_contributes_a_source(tmp_path):
    # Regression: the news query's results were all dropped in the first Datadog run
    # because the acquisition query's official pages took both news_deals places.
    services, _ = fake_services(tmp_path)

    state = run_research("Acme", "acme.example", services)

    urls = {source.url for source in state["sources"]}
    for query in state["queries"]:
        found = {r.url for r in state["search_results"] if r.query == query.query}
        assert found & urls, f"no source kept from “{query.query}”"


def test_expert_review_is_logged_but_never_shown_in_the_brief(tmp_path):
    services, _ = fake_services(tmp_path)

    state = run_research("Acme", "acme.example", services)
    log_path = services.log.save(services.budget, {})

    assert state["review"].verdict == "improvements_recommended"
    for hidden in ("Expert review", "Customer count", "Acme acquisition 2026", "verdict"):
        assert hidden not in state["markdown"]
    review_step = json.loads(log_path.read_text())["steps"][-1]
    assert review_step["name"] == "11 expert_review"
    logged = json.loads(review_step["output"])
    assert logged["recommendations"][0]["suggestion"] == "Search 'Acme acquisition 2026'."


def test_failed_review_leaves_the_brief_untouched(tmp_path):
    class FailingReviewLLM(FakeLLM):
        def run_agent(self, system, user, tools, finish, step, max_tool_calls, min_tool_calls=0):
            if finish.__name__ == "ExpertReview":
                raise TimeoutError("The AI timed out")
            return super().run_agent(
                system, user, tools, finish, step, max_tool_calls, min_tool_calls
            )

        def structured(self, schema, system, user, step):
            if schema.__name__ == "ExpertReview":
                raise TimeoutError("The AI timed out")
            return super().structured(schema, system, user, step)

    normal, _ = fake_services(tmp_path)
    failing, _ = fake_services(tmp_path, llm=FailingReviewLLM())

    assert run_research("Acme", "acme.example", failing)["review"] is None
    assert (
        run_research("Acme", "acme.example", failing)["markdown"]
        == run_research("Acme", "acme.example", normal)["markdown"]
    )


def test_review_verdict_always_matches_its_recommendations(tmp_path):
    # Regression: the first real review said "no_changes_needed" while recommending fixes.
    class ContradictoryReviewLLM(FakeLLM):
        def structured(self, schema, system, user, step):
            result = super().structured(schema, system, user, step)
            if schema.__name__ == "ExpertReview":
                result.verdict = "no_changes_needed"
            return result

        def run_agent(self, system, user, tools, finish, step, max_tool_calls, min_tool_calls=0):
            result = super().run_agent(
                system, user, tools, finish, step, max_tool_calls, min_tool_calls
            )
            if finish.__name__ == "ExpertReview":
                result.verdict = "no_changes_needed"
            return result

    services, _ = fake_services(tmp_path, llm=ContradictoryReviewLLM())

    assert run_research("Acme", "acme.example", services)["review"].verdict == (
        "improvements_recommended"
    )


def test_people_analyst_searches_for_a_missing_leader_and_cites_it(tmp_path):
    services, _ = fake_services(tmp_path)

    state = run_research("Acme", "acme.example", services)
    log_path = services.log.save(services.budget, {})

    cto = next(b for b in state["brief"].people if "Sam Roe" in b.text)
    new_source = next(s for s in state["extra_sources"] if s.id == cto.source_ids[0])
    shown = re.search(r"^- Sam Roe, CTO \[(\d+)\]", state["markdown"], re.MULTILINE).group(1)
    assert f"[{shown}] {new_source.title} — {new_source.url}" in state["markdown"]
    # The People analyst's search came from its own credit, leaving the shared pool whole.
    assert services.budget.pool_credits == {"people": 0, "analysts": 2, "reviewer": 1}
    people_step = next(
        s for s in json.loads(log_path.read_text())["steps"] if s["name"] == "6 analyst (people)"
    )
    assert people_step["stop_reason"] == "finished"
    assert people_step["trace"][0]["action"] == "SearchWeb"
    assert people_step["trace"][0]["reason"] == "Only the CEO is in my sources."


def test_reviewer_checks_sources_with_its_tools_and_logs_gap_kinds(tmp_path):
    services, _ = fake_services(tmp_path)

    run_research("Acme", "acme.example", services)
    log_path = services.log.save(services.budget, {})

    review_step = json.loads(log_path.read_text())["steps"][-1]
    assert review_step["trace"][0]["action"] == "FindInSources"
    assert "Revenue was $2,684 million" in review_step["trace"][0]["observation"]
    gap = json.loads(review_step["output"])["missing_information"][0]
    assert gap["kind"] == "likely_not_public"


def test_failed_agent_loop_falls_back_to_a_one_shot_analyst(tmp_path):
    services, _ = fake_services(tmp_path, llm=FakeLLM(agent_failing_groups=("financials",)))

    state = run_research("Acme", "acme.example", services)
    log_path = services.log.save(services.budget, {})

    assert "Revenue: $2.684 billion" in state["markdown"]
    financials = next(
        s
        for s in json.loads(log_path.read_text())["steps"]
        if s["name"] == "6 analyst (financials)"
    )
    assert financials["stop_reason"].startswith("agent failed (TimeoutError)")


def test_actionable_gaps_become_recommendations_when_the_model_lists_none():
    # Regression: a real review listed "not_searched" gaps, gave no recommendations,
    # and so was recorded as "no_changes_needed".
    review = fake_review()
    review.recommendations = []
    review.missing_information.append(
        Gap(item="Head of product", kind="not_searched", suggestion="Search 'Acme VP product'.")
    )

    settle_verdict(review)

    assert review.verdict == "improvements_recommended"
    # The likely_not_public "Customer count" gap becomes a question to ask, not a fix.
    assert [r.issue for r in review.recommendations] == ["Head of product"]


def test_low_scores_become_recommendations_when_the_model_lists_none():
    # Regression: a real review scored accuracy 2/5 with no recommendations and was
    # recorded as "no_changes_needed".
    review = fake_review()
    review.recommendations = []
    review.missing_information = []
    review.accuracy.score = 2

    settle_verdict(review)

    assert review.verdict == "improvements_recommended"
    assert review.recommendations[0].section == "accuracy"
    assert review.recommendations[0].priority == "high"


@pytest.mark.parametrize(
    "url, official",
    [
        ("https://datadoghq.com/about", True),
        ("https://investors.datadoghq.com/news", True),
        ("https://www.datadoghq.com/blog", True),
        ("https://notdatadoghq.com/fake", False),  # regression: look-alikes counted as official
        ("https://datadoghq.com.evil.example/x", False),
    ],
)
def test_only_the_company_domain_and_subdomains_are_official(url, official):
    assert is_official(url, "datadoghq.com") == official


def test_people_and_channels_show_only_published_emails_and_phones(tmp_path):
    services, _ = fake_services(tmp_path)

    markdown = run_research("Acme", "acme.example", services)["markdown"]

    email_cite = re.search(
        r"- Jane Doe, CEO \[1\] · Email: jane\.doe@acme\.example \[(\d+)\]", markdown
    )
    assert email_cite
    # Sam Roe's email was guessed, so it is dropped: his line has no contact details.
    assert re.search(r"^- Sam Roe, CTO \[\d+\]$", markdown, re.MULTILINE)
    assert "sam.roe@" not in markdown
    # A dropped contact detail is logged, not shown: the note was clutter (Lightspeed).
    assert "an email for Sam Roe" not in markdown
    assert "## How to reach them" in markdown
    contact_page = email_cite.group(1)  # the contact page is cited for both
    assert f"- **Partnerships:** Partner team: partners@acme.example [{contact_page}]" in markdown
    assert f"- **Sales:** Sales line: +1 612 517 2100 [{contact_page}]" in markdown
    # No press email and no line for a team with nothing found.
    assert "press@" not in markdown and "Main contact" not in markdown
    assert f"[{contact_page}] Company website — https://acme.example/contact" in markdown
    # Contact sections come before the questions.
    assert markdown.index("## People to know") < markdown.index("## How to reach them")
    assert markdown.index("## How to reach them") < markdown.index("## Questions to ask")


def test_internal_review_renders_as_readable_markdown(tmp_path):
    review = fake_review()
    checks = [{"action": "FindInSources", "args": {"text": "Revenue"}, "reason": "verify"}]

    text = render_review("Acme", review, checks)

    assert text.startswith("# Internal review: Acme\n\n_Not shown to users.")
    assert "**Verdict:** improvements recommended" in text
    assert "- **accuracy: 4/5** Figures match source [1]." in text
    assert "- **[high] Past business deals:** No deals listed." in text
    assert "- **likely not public:** Customer count" in text
    assert "1. FindInSources {'text': 'Revenue'} (verify)" in text


class OfflineSearch(FakeSearch):
    def search(self, query, step):
        raise ConnectionError("offline")

    def extract(self, urls, step):
        raise ConnectionError("offline")


def test_no_internet_gives_a_plain_message_and_skips_the_writer(tmp_path):
    # Found in a stress test: an offline run produced an empty brief full of
    # "not found" and still spent an AI call writing it.
    services, _ = fake_services(tmp_path, search=OfflineSearch())

    state = run_research("Acme", "acme.example", services)

    assert brief_problem(state) == NO_SOURCES
    writer = next(s for s in services.log.steps if s.name == "7 write_brief")
    assert writer.output == "skipped: no facts" and writer.llm_calls == 0
    reviewer = next(s for s in services.log.steps if s.name == "11 expert_review")
    assert reviewer.llm_calls == 0


def test_a_normal_run_has_no_problem(tmp_path):
    services, _ = fake_services(tmp_path)

    assert brief_problem(run_research("Acme", "acme.example", services)) is None


def test_reviewer_sees_the_same_source_numbers_as_the_brief(tmp_path):
    # Regression: the brief renumbers sources in reading order, but the reviewer was given
    # internal ids, so its "[10]" was a different page and it reported a false error.
    services, _ = fake_services(tmp_path)

    state = run_research("Acme", "acme.example", services)

    shown = re.search(r"^- Sam Roe, CTO \[(\d+)\]", state["markdown"], re.MULTILINE).group(1)
    listed = re.search(rf"^\[{shown}\] (.+?) — ", state["markdown"], re.MULTILINE).group(1)
    assert f"[{shown}] {listed} (" in services.llm.reviewer_prompt


def test_a_page_goes_to_every_analyst_whose_topics_it_mentions():
    # Regression (Datadog brief): the market cap was on a page found by the overview
    # search, so the financials analyst never saw it.
    profile = Source(
        id=10,
        url="https://umbrex.example/datadog",
        title="Datadog profile",
        groups=["overview"],
        content="| Market Cap | $78.61B |\nOlivier Pomel is the CEO.",
    )
    plain = profile.model_copy(update={"content": "Datadog makes monitoring software."})

    assert groups_for(profile) == ["overview", "financials", "people"]
    assert groups_for(plain) == ["overview"]


def test_research_refuses_a_website_that_doesnt_mention_the_company(tmp_path):
    services, _ = fake_services(tmp_path, sites={"Acme": "name_not_on_page"})

    with pytest.raises(InvalidInput, match="doesn't mention “Acme”"):
        run_research("Acme", "acme.example", services)
    assert services.budget.credits_used == 0


def selected_sources(tmp_path, results_per_query: dict[str, tuple[str, int, float]]):
    """Run source selection on made-up search results: query -> (group, count, score)."""
    from types import SimpleNamespace

    from firmfinds.core.models import SearchQuery, SearchResult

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
    services, _ = fake_services(tmp_path)
    state = {"website": "https://acme.example", "queries": queries, "search_results": results}
    return select_sources(state, SimpleNamespace(context=services))["sources"]


def test_every_section_gets_two_sources_even_when_others_score_higher(tmp_path):
    # Found by a fake-bug run: nothing tested that a low-scoring section keeps 2 sources.
    sources = selected_sources(
        tmp_path, {"news": ("news_deals", 12, 0.9), "people": ("people", 2, 0.1)}
    )

    assert sum("people" in s.groups for s in sources) == 2


def test_at_most_eleven_web_pages_are_chosen(tmp_path):
    # Found by a fake-bug run: the cap on pages to read (and pay for) wasn't tested.
    sources = selected_sources(tmp_path, {"a": ("overview", 12, 0.9), "b": ("financials", 12, 0.8)})

    assert len(sources) == 11


def test_facts_citing_sources_the_analyst_never_had_are_dropped(tmp_path):
    # Found by a fake-bug run: a fact citing an unknown source id stayed in the findings.
    from firmfinds.core.models import AnalystFindings, Fact

    class InventsASource(FakeLLM):
        def run_agent(self, system, user, tools, finish, step, max_tool_calls, min_tool_calls=0):
            answer = super().run_agent(
                system, user, tools, finish, step, max_tool_calls, min_tool_calls
            )
            if finish is AnalystFindings:
                answer.facts.append(
                    Fact(section="tldr", claim="Acme has 9 offices.", source_ids=[999])
                )
            return answer

    services, _ = fake_services(tmp_path, llm=InventsASource())

    state = run_research("Acme", "acme.example", services)

    claims = [fact.claim for findings in state["findings"] for fact in findings.facts]
    assert "Acme has 9 offices." not in claims


def test_when_full_pages_cannot_be_read_the_brief_uses_search_snippets(tmp_path):
    class NoFullPages(FakeSearch):
        def extract(self, urls, step):
            raise TimeoutError("extract timed out")

    services, _ = fake_services(tmp_path, search=NoFullPages())

    state = run_research("Acme", "acme.example", services)

    assert any("using search snippets" in error for error in state["errors"])
    assert "## TL;DR" in state["markdown"]


def test_with_no_time_left_the_ai_steps_are_skipped_not_run_late(tmp_path, monkeypatch):
    services, _ = fake_services(tmp_path)
    monkeypatch.setattr(services.budget, "time_left", lambda: 5.0)

    state = run_research("Acme", "acme.example", services)

    skipped = [step.name for step in services.log.steps if step.error == "skipped: time limit"]
    assert any(name.startswith("6 analyst") for name in skipped)
    assert state.get("review") is None


def test_long_pages_are_kept_whole_for_retrieval(tmp_path):
    # RAG part A: pages used to be cut at 6,000 characters; facts deep in annual reports
    # and leadership pages were never seen.
    long_page = "Acme grew its business in every region last year. " * 300 + "CFO: Maria Gomez."

    class LongPages(FakeSearch):
        def extract(self, urls, step):
            return dict.fromkeys(urls, long_page)

    services, _ = fake_services(tmp_path, search=LongPages())
    source = Source(id=1, url="https://news.example/a", title="A", groups=["overview"])

    update = extract_sources({"sources": [source], "profile_pages": {}}, Runtime(services))

    [kept] = update["sources"]
    assert len(kept.content) > MAX_SOURCE_CHARS
    assert kept.content.endswith("CFO: Maria Gomez.")


class Runtime:
    """The part of LangGraph's runtime a step uses: the shared services."""

    def __init__(self, context):
        self.context = context
