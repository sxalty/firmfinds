"""A brief that reads finished: quiet marks on partly confirmed lines (2026-11-08)."""

from firmfinds.core.models import Bullet
from firmfinds.research.render import Citer, render_bullet
from firmfinds.web.sheet_html import brief_html


def test_a_partly_confirmed_line_is_marked_after_its_citations():
    line = Bullet(text="Acme sells software.", source_ids=[3], tag="unconfirmed")

    assert render_bullet(line, Citer()) == "- Acme sells software. [1] **⚠ Partly confirmed**"


def test_the_mark_explains_itself_on_the_page():
    page = brief_html("## TL;DR\n\n- Acme sells software. **⚠ Partly confirmed**\n")["html"]

    assert 'class="tag tone-caution partly-mark"' in page and "data-tip=" in page
