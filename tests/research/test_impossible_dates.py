"""A date that can't exist, written by the AI or printed on a page, must never lose the whole
brief: without care, one such line failed the run after its credits were spent."""

from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.core.models import Brief, Bullet, Source
from firmfinds.research.changes import changes_since, latest_date
from firmfinds.research.checks import check_brief
from tests.fakes import FakeLLM, fake_brief
from tests.web.test_app import OneAccount, events, make_client, research
from tests.web.test_saved_briefs import ACME, SIGNED_IN

IMPOSSIBLE = [
    "February 30, 2026: Acme bought Beta",
    "June 31, 2026: Acme bought Beta",
    "Sept 31, 2026: Acme bought Beta",
    "31/02/2026: Acme bought Beta",
]


def checked_developments(text: str) -> list[str]:
    brief = Brief(
        tldr=[],
        financials=[],
        developments=[
            Bullet(text=text, source_ids=[1]),
            Bullet(text="June 30, 2026: Acme opened an office", source_ids=[1]),
        ],
        deals=[],
        growth=[],
        people=[],
        questions=[],
    )
    source = Source(
        id=1,
        url="https://a.example",
        title="News",
        groups=["news_deals"],
        content=f"{text}. On June 30, 2026 Acme opened an office.",
    )
    return [bullet.text for bullet in check_brief(brief, [], [source])[0].developments]


@pytest.mark.parametrize("text", IMPOSSIBLE)
def test_an_impossible_date_is_left_out_and_the_other_lines_stay(text):
    assert checked_developments(text) == ["June 30, 2026: Acme opened an office"]


def test_an_ambiguous_date_is_still_kept_as_written():
    # 05/06/2026 exists either way, so it's only unclear, not impossible.
    assert "05/06/2026: Acme bought Beta" in checked_developments("05/06/2026: Acme bought Beta")


class WriterWithImpossibleDate(FakeLLM):
    def structured(self, schema, system, user, step):
        if schema is Brief:
            brief = fake_brief([])
            brief.developments = [
                Bullet(text="June 31, 2026: Acme launched Acme AI", source_ids=[1]),
                Bullet(text="June 10, 2026: Acme launched Acme AI", source_ids=[1]),
            ]
            return brief
        return super().structured(schema, system, user, step)


def test_a_writer_inventing_an_impossible_date_does_not_lose_the_brief(tmp_path):
    _, client = make_client(tmp_path, llm=WriterWithImpossibleDate())

    received = dict(events(research(client)))

    assert "error" not in received
    assert "June 10, 2026" in received["brief"]["markdown"]
    assert "June 31, 2026" not in received["brief"]["markdown"]


@pytest.mark.parametrize(
    "line",
    ["June 31, 2026 results", "Sept 45, 2026", "February 30 2026"],
)
def test_comparing_briefs_ignores_a_date_that_cannot_exist(line):
    assert latest_date(line) is None


@pytest.mark.parametrize("line", ["99 Sep 2026", "00 Sep 2026"])
def test_a_number_that_cannot_be_a_day_still_leaves_its_month(line):
    assert latest_date(line) == datetime(2026, 9, 30).date()


def test_a_price_just_before_a_month_does_not_stop_the_comparison():
    # "$4.75 Jun 2026" reads like the day 75 of June; the month is what it means.
    assert latest_date("Cash: $4.75 Jun 2026") == datetime(2026, 6, 30).date()


DATE_PIECES = st.lists(
    st.sampled_from(
        ["Feb", "February", "June", "Sept.", "30", "31", "00", "99", ",", "2026", "Q5", "FY", ":"]
    ),
    max_size=6,
).map(" ".join)


@given(DATE_PIECES, DATE_PIECES)
def test_no_text_can_stop_two_briefs_being_compared(old_line, new_line):
    old = f"# A\n\n## Financial transparency\n\n- Revenue: {old_line}\n"
    new = f"# A\n\n## Financial transparency\n\n- Revenue: {new_line}\n\n"
    new += f"## Recent developments\n\n- {new_line}\n"

    changes_since(old, new, datetime(2026, 1, 1, tzinfo=UTC))


def test_an_old_saved_brief_with_an_impossible_date_does_not_lose_the_new_brief(tmp_path):
    briefs = MemoryBriefs()
    old = (
        "# Acme\n\n## Financial transparency\n\n- **Reported:** Revenue: $1 on June 31, 2026 [1]\n"
    )
    research_record = {"version": 1, "website": "https://acme.example", "facts": []}
    briefs.save("user-1", "Acme", {"company": "Acme", "markdown": old, "research": research_record})
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    received = dict(events(client.get("/api/research", params=ACME, headers=SIGNED_IN)))

    assert "error" not in received and received["brief"]["markdown"]
