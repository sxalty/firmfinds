from firmfinds.core.models import Brief, Bullet, PersonContact, Source
from firmfinds.research.render import Citer, render_markdown, render_person

CEO = Bullet(text="Jane Doe, CEO", source_ids=[1])


def test_person_without_published_contact_details_gets_nothing_extra():
    assert render_person(CEO, [], Citer()) == "- Jane Doe, CEO [1]"


def test_person_shows_a_published_email():
    contact = PersonContact(name="Jane Doe", email="jane@acme.example", source_ids=[9])

    # Source 9 is the second source this reader meets, so it shows as [2].
    assert render_person(CEO, [contact], Citer()) == (
        "- Jane Doe, CEO [1] · Email: jane@acme.example [2]"
    )


def test_contact_is_only_matched_to_its_own_person():
    # A nameless contact must not attach to every line (regression).
    other = PersonContact(name="Sam Roe", email="sam@acme.example", source_ids=[5])
    nameless = PersonContact(name="", email="x@acme.example", source_ids=[5])

    assert render_person(CEO, [other, nameless], Citer()) == "- Jane Doe, CEO [1]"


def test_a_source_shared_by_every_item_is_cited_once_by_the_heading():
    brief = Brief(
        tldr=[
            Bullet(text="Sells software.", source_ids=[1]),
            Bullet(text="Since 2010.", source_ids=[2]),
        ],
        financials=[],
        developments=[],
        deals=[],
        growth=[],
        people=[
            Bullet(text="Jane Doe, CEO", source_ids=[10]),
            Bullet(text="Sam Roe, CTO", source_ids=[10]),
        ],
        questions=[],
    )
    sources = [
        Source(id=n, url=f"https://s{n}.example", title=f"S{n}", groups=["people"])
        for n in (1, 2, 10)
    ]

    markdown = render_markdown("Acme", "https://acme.example", brief, sources, [], [])

    people = markdown.split("## People to know")[1].split("##")[0]
    assert "_All from [3]_" in people  # source 10, numbered by reading order
    assert "- Jane Doe, CEO\n" in people  # no [10] on the line
    assert "[3] S10 — https://s10.example" in markdown  # still in Sources
    tldr = markdown.split("## TL;DR")[1].split("##")[0]
    assert "All from" not in tldr and "- Sells software. [1]" in tldr


def test_empty_questions_say_so_like_other_sections():
    empty = Brief(
        tldr=[], financials=[], developments=[], deals=[], growth=[], people=[], questions=[]
    )

    markdown = render_markdown("Acme", "https://acme.example", empty, [], [], [])

    assert "## Questions to ask\n\n_No questions could be written from the sources._" in markdown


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
        growth=[],
        people=[],
        questions=[],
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
    # Found by a fake-bug run: nothing tested the "older than 12 months" flag.
    from datetime import UTC, datetime, timedelta

    from firmfinds.research.render import render_markdown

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
        growth=[],
        people=[],
        questions=[],
    )

    markdown = render_markdown("Acme", "https://acme.example", brief, [old, new], [], [])

    assert "[1] Old — https://old.example" in markdown
    old_line = next(line for line in markdown.splitlines() if line.startswith("[1] Old"))
    new_line = next(line for line in markdown.splitlines() if line.startswith("[2] New"))
    assert "⚠ older than 12 months" in old_line and "older" not in new_line


def test_a_cited_bullet_is_never_labelled_not_found():
    # Regression (Datadog on Lumen): every TL;DR bullet cited sources yet was tagged
    # 'unavailable', so the brief said "Not found in sources" next to citations.
    cited = Bullet(text="Acme sells monitoring software.", source_ids=[1], tag="unavailable")
    missing = Bullet(text="Funding: not found in the sources checked.", tag="unavailable")

    assert cited.tag == ""
    assert missing.tag == "unavailable"


def test_the_financial_summary_opens_financial_transparency_labeled_as_analysis():
    brief = Brief(
        tldr=[],
        financials=[Bullet(text="Revenue: $3.43 billion in 2025.", source_ids=[1], tag="reported")],
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
        financial_summary="Growing fast: likely has budget.",
    )
    sources = [Source(id=1, url="https://s1.example", title="S1", groups=["financials"])]

    markdown = render_markdown("Acme", "https://acme.example", brief, sources, [], [])

    section = markdown.split("## Financial transparency")[1].split("##")[0]
    assert section.lstrip().startswith("**What this means (analysis):** Growing fast")
    assert section.index("What this means") < section.index("Revenue:")


def financials_shown(financials):
    brief = Brief(
        tldr=[],
        financials=financials,
        developments=[],
        deals=[],
        growth=[],
        people=[],
        questions=[],
    )
    markdown = render_markdown("Acme", "https://acme.example", brief, SOURCES, [], [])
    return markdown.split("## Financial transparency")[1].split("##")[0]


SOURCES = [Source(id=1, url="https://s1.example", title="S1", groups=["financials"])]


def test_core_figures_the_writer_skipped_say_not_found():
    # Regression (Ramp, 2026-10-28): the brief had no profitability line at all.
    section = financials_shown(
        [Bullet(text="Revenue: past $1.5 billion annualized.", source_ids=[1], tag="estimate")]
    )

    assert "- **Not found in sources:** Profitability: not found in the sources checked" in section
    assert "Funding: not found" in section and "Valuation: not found" in section
    assert "Revenue: not found" not in section


def test_a_public_company_is_not_asked_for_funding_rounds():
    section = financials_shown(
        [Bullet(text="Market cap: $78 billion.", source_ids=[1], tag="estimate")]
    )

    assert "Funding: not found" not in section and "Valuation: not found" not in section
    assert "Revenue: not found" in section


def test_an_empty_financials_section_stays_empty():
    assert "_No sourced information found._" in financials_shown([])


def test_empty_slots_other_than_core_figures_are_left_out():
    # Ramp (2026-10-28): six "not found" lines for growth trend, cash, outlook… was clutter.
    section = financials_shown(
        [
            Bullet(text="Revenue: $2 billion annualized.", source_ids=[1], tag="reported"),
            Bullet(text="Outlook: not found in the sources checked", tag="unavailable"),
            Bullet(text="Valuation: not found in the sources checked", tag="unavailable"),
        ]
    )

    assert "Outlook" not in section and "Valuation: not found" in section


def test_a_figure_named_in_another_line_gets_no_not_found_line():
    # Ramp (2026-10-28): "Funding: … at a $60 billion valuation" and "Valuation: not found".
    section = financials_shown(
        [
            Bullet(text="Funding: $1.85 billion, valuing it at $60 billion.", source_ids=[1]),
            Bullet(text="Growth trend: annualized revenue doubled.", source_ids=[1]),
        ]
    )

    assert "Valuation: not found" not in section
    # Ramp (2026-10-28): revenue named in another line is not a revenue figure.
    assert "Revenue: not found" in section


def test_a_backup_model_note_comes_first_in_reliability_notes():
    brief = Brief(
        tldr=[], financials=[], developments=[], deals=[], growth=[], people=[], questions=[]
    )
    brief.caveats = ["Revenue is from a press report."]
    note = "The main AI model was down, so we downgraded to a backup model: beam-1.0."

    markdown = render_markdown(
        "Acme", "https://acme.example", brief, [], [], [], model_notes=[note]
    )

    notes = markdown.split("## Reliability notes\n\n")[1]
    assert notes.startswith(f"- {note}\n- Revenue is from a press report.")
