"""Metamorphic tests: where the right output is unknown (it depends on web pages and
the AI), related inputs must give related outputs.

Metamorphic testing is the standard answer to the "oracle problem" in testing AI
systems (Cho, Ruberto and Terragni 2025; the 2026 survey of metamorphic testing and
LLMs). These run the real workflow code with the offline fakes, so they cost nothing.
"""

import random
from datetime import UTC, datetime

from hypothesis import given, settings
from hypothesis import strategies as st

from firmfinds.core.models import Brief, Bullet, Fact, Source
from firmfinds.discovery.graph import clean_criteria, run_discovery
from firmfinds.research.checks import check_brief
from firmfinds.research.evidence import passages
from firmfinds.research.graph import run_research
from firmfinds.research.render import render_markdown
from tests.discovery.test_graph import company
from tests.fakes import FakeLLM, fake_services

NOW = datetime(2026, 10, 22, tzinfo=UTC)


def same_site(url: str) -> str:
    return url.replace("://www.", "://")


def source(i: int, content: str = "") -> Source:
    return Source(
        id=i,
        url=f"https://acme.example/{i}",
        title=f"Page {i}",
        content=content or f"Acme fact {i}. Revenue was $2,684 million in 2025.",
        groups=["overview"],
    )


BRIEF = Brief(
    tldr=[Bullet(text="Acme sells monitoring software.", source_ids=[1, 2])],
    financials=[
        Bullet(text="Revenue was $2,684 million in 2025.", source_ids=[2], tag="reported"),
        Bullet(text="Revenue was $9,999 million in 2025.", source_ids=[3], tag="reported"),
    ],
    developments=[Bullet(text="June 2025: Acme launched Acme AI.", source_ids=[3])],
    deals=[],
    growth=[Bullet(text="Room to grow in Europe.", source_ids=[1])],
    people=[Bullet(text="Jane Doe, CEO", source_ids=[4])],
    questions=["What comes after Acme AI?"],
)
FACTS = [Fact(section="financials", claim="Revenue was $2,684 million.", source_ids=[2])]
SOURCES = [source(i) for i in range(1, 6)]


@settings(max_examples=50)
@given(st.permutations(SOURCES))
def test_the_order_sources_were_found_in_does_not_change_the_checks(shuffled):
    assert check_brief(BRIEF, FACTS, shuffled) == check_brief(BRIEF, FACTS, SOURCES)


def test_a_source_nobody_cites_does_not_change_the_brief():
    plain = render_markdown("Acme", "https://acme.example", BRIEF, SOURCES, [], [], now=NOW)
    extra = SOURCES + [source(99, "An unrelated page about something else.")]

    with_extra = render_markdown("Acme", "https://acme.example", BRIEF, extra, [], [], now=NOW)

    assert with_extra.split("## Sources")[0] == plain.split("## Sources")[0]


@given(st.text(alphabet="abcdefghij .", max_size=200))
def test_the_evidence_for_a_claim_does_not_depend_on_text_appended_later(extra):
    content = "Acme reported revenue of $2,684 million. The CEO is Jane Doe. Offices: Austin."
    claim = "Acme revenue was $2,684 million"

    best = passages(claim, content, count=1)

    # Appending sentences may add better matches, but never changes what was there.
    assert best[0] in content
    assert passages(claim, content + " " + extra, count=3)[0].startswith("Acme reported")


def test_running_the_same_research_twice_gives_the_same_brief(tmp_path):
    first, _ = fake_services(tmp_path / "1")
    second, _ = fake_services(tmp_path / "2")

    one = run_research("Acme", "acme.example", first)
    two = run_research("Acme", "acme.example", second)

    assert one["markdown"] == two["markdown"]


def test_how_the_name_and_website_are_typed_does_not_change_the_research(tmp_path):
    plain, _ = fake_services(tmp_path / "plain")
    messy, _ = fake_services(tmp_path / "messy")

    one = run_research("Acme", "acme.example", plain)
    two = run_research("  Acme  ", "HTTPS://WWW.ACME.EXAMPLE/", messy)

    assert two["company"] == "Acme"
    # The same pages ("www." is kept as typed, and is the same site).
    assert [same_site(s.url) for s in one["sources"]] == [same_site(s.url) for s in two["sources"]]
    assert one["removed_claims"] == two["removed_claims"]


def test_the_order_the_ai_lists_companies_in_does_not_change_who_is_shown(tmp_path):
    criteria = clean_criteria("B2B SaaS", "Minnesota Twin Cities", "100-200")
    candidates = [
        company("Calabrio", "calabrio.com", "150"),
        company("Jamf", "jamf.com", "120"),
        company("Code42", "code42.com", "180"),
        company("SPS Commerce", "spscommerce.com", "190"),
    ]
    reordered = candidates[:]
    random.Random(7).shuffle(reordered)

    shown = []
    for i, listed in enumerate((candidates, reordered)):
        services, _ = fake_services(tmp_path / str(i), llm=FakeLLM(discovery_candidates=listed))
        state = run_discovery(criteria, services)
        shown.append(sorted(m.candidate.name for m in state["matches"]))

    assert shown[0] == shown[1]
