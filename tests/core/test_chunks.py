"""Retrieval within a page: chunks, BM25 ranking, and the focused reading of long pages."""

from hypothesis import given
from hypothesis import strategies as st

from firmfinds.core.chunks import (
    CHUNK_CHARS,
    GAP,
    MAX_RETRIEVED_CHARS,
    MIN_CHUNK_CHARS,
    RETRIEVED_CHARS,
    bm25,
    chunk_text,
    extra_chars,
    figures,
    focus,
    in_turn,
    rank,
    tokens,
)
from firmfinds.core.pages import MAX_SOURCE_CHARS

LEADERS = "\n".join(
    f"## Leader Number{n}\nChief Something Officer {n}\n"
    + f"Leader {n} has led teams at several companies for many years. " * 4
    for n in range(12)
)


def test_chunks_follow_headings_and_keep_a_name_with_its_title():
    chunks = chunk_text("## Sara Varni\nChief Marketing Officer\n" + "Sara grew brands. " * 60)

    assert chunks[0].startswith("## Sara Varni\nChief Marketing Officer")
    # A heading may carry a full chunk of text under it.
    assert all(len(chunk) <= CHUNK_CHARS + MIN_CHUNK_CHARS for chunk in chunks)


@given(st.lists(st.text(alphabet="abc .\n#", min_size=1, max_size=300), max_size=20))
def test_chunks_lose_no_words(lines):
    text = "\n".join(lines)

    assert "".join("".join(chunk_text(text)).split()) == "".join(text.split())


def test_a_job_title_abbreviation_matches_the_title_written_out():
    chunks = ["David Obstler, Chief Financial Officer", "Our offices are in New York"]

    assert rank("Who is the CFO?", chunks) == [0]


def test_rare_shared_words_count_more_than_common_ones():
    chunks = ["revenue revenue revenue grew", "revenue grew; Eppo was acquired", "about us"]

    scores = bm25("Datadog acquired Eppo revenue", chunks)

    assert scores[1] > scores[0] > scores[2] == 0


def test_a_short_page_is_read_whole():
    assert focus("Acme sells rockets.", ["revenue"]) == "Acme sells rockets."


def test_a_long_page_keeps_its_opening_and_adds_its_best_parts_from_the_rest():
    opening = "# Acme Corp annual report\nAcme makes rockets.\n" + LEADERS
    results = "## Results\nRevenue for fiscal 2025 was $3.4 billion, up 28%."
    page = f"{opening}\n{LEADERS}\n{LEADERS}\n{results}"

    read = focus(page, ["fiscal year revenue"])

    assert read.startswith(opening[: MAX_SOURCE_CHARS - CHUNK_CHARS])  # the opening is kept
    assert "Revenue for fiscal 2025 was $3.4 billion" in read  # found deep in the page
    assert GAP in read  # leaders in between were left out
    assert len(read) <= MAX_SOURCE_CHARS + CHUNK_CHARS + RETRIEVED_CHARS


def test_figures_match_across_units_but_years_do_not():
    assert figures("$1.28 billion") == figures("$1,280 million") == ["~128"]
    assert figures("401,305") == figures("$401.3 million") == ["~401"]
    assert figures("in 2025 and 2026") == []


def test_an_email_in_a_question_finds_that_email():
    chunks = ["Contact Duolingo at press@duolingo.com.", "Investors: ir@duolingo.com"]

    assert rank("Contact Duolingo investors at ir@duolingo.com", chunks)[0] == 1


def test_each_question_gets_its_best_chunk_in_turn():
    assert in_turn([[3, 1, 2], [1, 4], [5]]) == [3, 1, 5, 4, 2]


def test_longer_pages_get_a_bigger_reading_budget_up_to_a_cap():
    short, long, huge = "a" * 9000, "a" * 46000, "a" * 100_000

    assert RETRIEVED_CHARS <= extra_chars(short) < extra_chars(long)
    assert extra_chars(huge) == MAX_RETRIEVED_CHARS


def test_each_question_reaches_its_own_part_of_a_long_page():
    filler = "\n".join(
        f"## Region {n}\nAcme sold rockets in region {n} last year." for n in range(250)
    )
    page = (
        "# Results\nAcme reported results.\n"
        + filler
        + "\n## Cash\nCash and cash flow from operations rose to $9 million.\n"
        + filler
        + "\n## Outlook\nAcme expects guidance of $5 billion."
    )

    read = focus(page, ["cash flow", "guidance outlook expects"])

    assert len(page) > MAX_SOURCE_CHARS + extra_chars(page)
    assert "cash flow from operations rose" in read
    assert "expects guidance of $5 billion" in read


def test_a_name_beats_titles_that_every_bio_shares():
    # On a leadership page "chief" and "officer" are everywhere; without rarity, a CEO
    # claim matched other people's bios instead of the CEO's own line.
    bios = [f"Person {n} is our Chief {n} Officer, chief officer of officers." for n in range(5)]

    best = rank("Olivier Pomel is Chief Executive Officer.", [*bios, "Olivier Pomel leads us."])

    assert best[0] == 5


def test_a_figure_in_billions_ranks_its_table_row_in_millions_first():
    rows = ["Bookings for FY 2026 are explained below.", "FY 2026 Bookings $283.5 $1,280"]

    assert "~128" in tokens("$1.28 billion")
    assert rank("FY 2026 bookings of $1.28 billion", rows)[0] == 1
