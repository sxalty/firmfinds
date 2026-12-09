from firmfinds.core.models import Brief, Bullet, Source
from firmfinds.research.render import Citer, render_markdown
from tests.fakes import brief_with

CEO = Bullet(text="Jane Doe, CEO", source_ids=[1])


def test_sources_are_numbered_in_reading_order_with_no_gaps():
    # Numbers like [2] [3] [1] [5] [10] … with gaps in the Sources list looked random.
    brief = Brief(
        tldr=[
            Bullet(text="Sells software.", source_ids=[12]),
            Bullet(text="Since 2010.", source_ids=[3, 12]),
        ],
        financials=[Bullet(text="Revenue grew.", source_ids=[7])],
        developments=[],
        deals=[],
        people=[],
    )
    sources = [
        Source(id=n, url=f"https://s{n}.example", title=f"S{n}", groups=["overview"])
        for n in (3, 7, 12, 20)
    ]
    cite = Citer()

    markdown = render_markdown("Acme", "https://acme.example", brief, sources, [], [], cite=cite)

    assert "- Sells software. [1]" in markdown
    assert "- Since 2010. [1][2]" in markdown
    assert "- Revenue grew. [3]" in markdown
    listed = markdown.split("## Sources")[1].strip().splitlines()
    assert [line.split("]")[0] + "]" for line in listed] == ["[1]", "[2]", "[3]"]
    assert listed[0].startswith("[1] S12") and "S20" not in markdown  # uncited: not listed
    assert cite.numbers == {12: 1, 3: 2, 7: 3}


def test_sources_over_a_year_old_are_flagged():
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    old = Source(
        id=1,
        url="https://old.example",
        title="Old",
        groups=["overview"],
        published_date=(now - timedelta(days=400)).isoformat(),
    )
    new = Source(
        id=2,
        url="https://new.example",
        title="New",
        groups=["overview"],
        published_date=(now - timedelta(days=30)).isoformat(),
    )
    brief = Brief(
        tldr=[Bullet(text="Acme sells software.", source_ids=[1, 2])],
        financials=[],
        developments=[],
        deals=[],
        people=[],
    )

    markdown = render_markdown("Acme", "https://acme.example", brief, [old, new], [], [])

    assert "[1] Old — https://old.example" in markdown
    old_line = next(line for line in markdown.splitlines() if line.startswith("[1] Old"))
    new_line = next(line for line in markdown.splitlines() if line.startswith("[2] New"))
    assert "⚠ older than 12 months" in old_line and "older" not in new_line


def test_every_sources_date_is_shown_in_one_form():
    """Regression: Tavily's dates came through as sent, so one source read "published
    Mon, 03 Nov 2025 14:02:11 GMT" and the next "published 2025-10-21T08:00:00"."""
    sources = [
        Source(
            id=1,
            url="https://a.example",
            title="A",
            groups=["overview"],
            published_date="Mon, 03 Nov 2025 14:02:11 GMT",
        ),
        Source(
            id=2,
            url="https://b.example",
            title="B",
            groups=["overview"],
            published_date="2025-10-21T08:00:00",
        ),
    ]
    brief = Brief(
        tldr=[Bullet(text="Acme sells software.", source_ids=[1, 2])],
        financials=[], developments=[], deals=[], people=[],
    )  # fmt: skip

    markdown = render_markdown("Acme", "https://acme.example", brief, sources, [], [])

    assert "[1] A — https://a.example · published 2025-11-03" in markdown
    assert "[2] B — https://b.example · published 2025-10-21" in markdown


def test_a_cited_bullet_is_never_labelled_not_found():
    # Regression (Datadog on Lumen): every TL;DR bullet cited sources yet was tagged
    # 'unavailable', so the brief said "Not found in sources" next to citations.
    cited = Bullet(text="Acme sells monitoring software.", source_ids=[1], tag="unavailable")
    missing = Bullet(text="Funding: not found in the sources checked.", tag="unavailable")

    assert cited.tag == ""
    assert missing.tag == "unavailable"


def test_the_financial_summary_opens_financial_transparency_labeled_as_analysis():
    brief = brief_with(
        financials=[Bullet(text="Revenue: $3.43 billion in 2025.", source_ids=[1], tag="reported")],
        financial_summary="Growing fast: likely has budget.",
    )
    sources = [Source(id=1, url="https://s1.example", title="S1", groups=["financials"])]

    markdown = render_markdown("Acme", "https://acme.example", brief, sources, [], [])

    section = markdown.split("## Financial transparency")[1].split("##")[0]
    assert section.lstrip().startswith("**What this means (analysis):** Growing fast")
    assert section.index("What this means") < section.index("Revenue:")


def financials_shown(financials):
    brief = brief_with(financials=financials)
    markdown = render_markdown("Acme", "https://acme.example", brief, SOURCES, [], [])
    return markdown.split("## Financial transparency")[1].split("##")[0]


SOURCES = [Source(id=1, url="https://s1.example", title="S1", groups=["financials"])]


def test_an_empty_financials_section_stays_empty():
    assert "_No sourced information found._" in financials_shown([])


def test_a_backup_model_note_comes_first_in_reliability_notes():
    brief = brief_with()
    brief.caveats = ["Revenue is from a press report."]
    note = "The main AI model was down, so we downgraded to a backup model: beam-1.0."

    markdown = render_markdown(
        "Acme", "https://acme.example", brief, [], [], [], model_notes=[note]
    )

    notes = markdown.split("## Reliability notes\n\n")[1]
    assert notes.startswith(f"- {note}\n- Revenue is from a press report.")
