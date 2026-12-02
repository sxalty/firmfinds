"""A brief that reads finished: quiet marks on partly confirmed lines and developments in
order (2026-11-08)."""

from firmfinds.core.models import Bullet
from firmfinds.research.checks import newest_first
from firmfinds.research.render import Citer, render_bullet
from firmfinds.web.sheet_html import brief_html


def test_a_partly_confirmed_line_is_marked_after_its_citations():
    line = Bullet(text="Acme sells software.", source_ids=[3], tag="unconfirmed")

    assert render_bullet(line, Citer()) == "- Acme sells software. [1] **⚠ Partly confirmed**"


def test_the_mark_explains_itself_on_the_page():
    page = brief_html("## TL;DR\n\n- Acme sells software. **⚠ Partly confirmed**\n")["html"]

    assert 'class="tag tone-caution partly-mark"' in page and "data-tip=" in page


def test_developments_are_newest_first_whatever_way_they_are_dated():
    written = [
        "2025: Older news.",
        "Q4 2026: A quarter.",
        "2026: Only the year.",
        "November 4, 2026: A day.",
        "First half of 2024: A half.",
        "2026-02: A numeric month.",
    ]
    ordered = sorted((Bullet(text=text) for text in written), key=newest_first)

    assert [bullet.text.split(":")[0] for bullet in ordered] == [
        "November 4, 2026",
        "Q4 2026",
        "2026-02",
        "2026",
        "2025",
        "First half of 2024",
    ]


def test_a_sentence_with_a_colon_is_not_a_date():
    line = Bullet(text="Datadog said in a long statement about 2024: results improved.")

    assert newest_first(line) == (0, 0, 0)
