"""Update mode: researching a company again from its last brief, spending less."""

from datetime import UTC, datetime, timedelta

from firmfinds.research.graph import build_research_graph, research_input, run_research
from firmfinds.research.history import research_record
from firmfinds.research.update import can_update, reused_findings, reused_sources, update_queries
from tests.fakes import FakeLLM, FakeSearch, fake_services

NOW = datetime(2026, 11, 4, tzinfo=UTC)


def record(days_ago: float = 7, full_days_ago: float | None = None, website="https://acme.example"):
    when = (NOW - timedelta(days=days_ago)).isoformat()
    full = (
        NOW - timedelta(days=full_days_ago if full_days_ago is not None else days_ago)
    ).isoformat()
    return {
        "version": 1,
        "website": website,
        "researched_at": when,
        "full_research_at": full,
        "facts": [
            {
                "section": "people",
                "claim": "Jane Doe is CEO.",
                "source_ids": [7],
                "kind": "fact",
                "evidence": [{"source_id": 7, "text": "Jane Doe, Chief Executive Officer"}],
            }
        ],
        "sources": [
            {
                "id": 7,
                "url": "https://acme.example/about",
                "title": "About",
                "groups": ["people"],
                "official": True,
            },
            {
                "id": 9,
                "url": "https://acme.example/contact",
                "title": "Contact",
                "groups": ["people"],
                "official": True,
            },
        ],
        "contacts": [],
        "channels": [
            {
                "channel": "partnerships",
                "label": "Partner team",
                "value": "partners@acme.example",
                "source_ids": [9],
            }
        ],
    }


def test_an_update_is_allowed_from_one_day_until_two_weeks_after_full_research():
    assert can_update(record(days_ago=3), "acme.example", NOW)
    assert not can_update(record(days_ago=0.5), "acme.example", NOW)  # the page offers it free
    assert not can_update(record(days_ago=3, full_days_ago=15), "acme.example", NOW)  # 2 weeks
    assert not can_update(record(days_ago=3), "other.example", NOW)  # maybe another company
    assert not can_update(record() | {"version": 0}, "acme.example", NOW)
    assert not can_update(None, "acme.example", NOW)


def test_an_update_searches_only_what_changes_fast_and_only_recently():
    queries = update_queries("Acme", record(days_ago=3), NOW)

    assert {q.group for q in queries} == {"financials", "news_deals"}
    assert all(q.time_range == "week" for q in queries)
    assert {q.time_range for q in update_queries("Acme", record(days_ago=10), NOW)} == {"month"}


def test_reused_facts_and_contacts_cite_renumbered_sources_with_their_passages():
    sources = reused_sources(record())
    findings = reused_findings(record())

    assert [s.id for s in sources] == [1, 2] and all(s.reused for s in sources)
    assert "Jane Doe, Chief Executive Officer" in sources[0].content
    assert "partners@acme.example" in sources[1].content  # so the contact passes the checks
    assert findings.facts[0].source_ids == [1]
    assert findings.channels[0].source_ids == [2]


def test_an_update_run_skips_the_site_the_slow_analysts_and_the_reviewer(tmp_path):
    services, _ = fake_services(tmp_path)
    first = run_research("Acme", "acme.example", services)
    previous = research_record(first, now=NOW - timedelta(days=3))

    search = FakeSearch()
    services, _ = fake_services(tmp_path, search=search)
    start = research_input("Acme", "acme.example") | {"previous": previous}
    state = build_research_graph().invoke(start, context=services)
    steps = {step.name: step for step in services.log.steps}

    assert len(search.queries) == 3  # instead of 9
    assert steps["1 fetch_profile"].output.startswith("skipped")
    assert sorted(n for n in steps if n.startswith("6 analyst")) == [
        "6 analyst (financials)",
        "6 analyst (news_deals)",
    ]
    assert steps["11 expert_review"].output.startswith("skipped")
    assert "## People to know" in state["markdown"] and "Jane Doe" in state["markdown"]
    # The next update still counts from the first full research.
    assert research_record(state)["full_research_at"] == previous["full_research_at"]


def test_an_update_fact_checks_only_claims_citing_a_new_source(tmp_path):
    # Regression (Datadog update, 2026-10-28): reused leaders were checked again against
    # their short saved passages, which lacked their titles, and 5 true leaders were removed.
    services, _ = fake_services(tmp_path)
    previous = research_record(
        run_research("Acme", "acme.example", services), now=NOW - timedelta(days=3)
    )
    # This checker rejects the leader, as the real one did from the short passage.
    services, _ = fake_services(tmp_path, llm=FakeLLM(verdicts={"Jane Doe": "not_supported"}))

    state = build_research_graph().invoke(
        research_input("Acme", "acme.example") | {"previous": previous}, context=services
    )

    assert any("Jane Doe" in bullet.text for bullet in state["brief"].people)
    assert not any("Jane Doe" in removed for removed in state.get("removed_claims", []))


def test_an_update_of_an_older_record_counts_from_that_records_own_date(tmp_path):
    # Regression (2026-10-29): a record saved before full_research_at existed made the
    # update count itself as the last full research.
    services, _ = fake_services(tmp_path)
    previous = research_record(
        run_research("Acme", "acme.example", services), now=NOW - timedelta(days=3)
    )
    del previous["full_research_at"]
    services, _ = fake_services(tmp_path)

    state = build_research_graph().invoke(
        research_input("Acme", "acme.example") | {"previous": previous}, context=services
    )

    assert research_record(state, now=NOW)["full_research_at"] == previous["researched_at"]
