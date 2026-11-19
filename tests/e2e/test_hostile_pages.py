"""A hostile web page, followed all the way into the reader's browser: the page puts a
prep sheet's HTML in as it is, so what a browser builds from it is what counts."""

import re

from playwright.sync_api import expect

from firmfinds.core.models import Brief, Bullet
from tests.e2e.firmfinds_page import FirmFinds
from tests.fakes import FakeLLM, FakeSearch
from tests.security.test_xss import ALLOWED_ATTRIBUTES

PLANTED_LINE = "Acme sells monitoring software to companies around the world href="
QUOTED_NAME = 'Its product is called "Monitor" onmouseover=alert(document.domain) style=color:red.'


class PlantedSearch(FakeSearch):
    """Every page opens with a line that matches the brief's first claim and ends in
    "href=", so that line becomes the claim's hover quote."""

    def extract(self, urls, step):
        pages = super().extract(urls, step)
        return {url: f"{PLANTED_LINE}\n{text}" for url, text in pages.items()}


class QuotingLLM(FakeLLM):
    """Writes one more line, quoting a product name as a page gave it. It cites another
    page than the first line does, so each line shows its own citation."""

    def structured(self, schema, system, user, step):
        answer = super().structured(schema, system, user, step)
        if isinstance(answer, Brief):
            answer.tldr.append(Bullet(text=QUOTED_NAME, source_ids=[2]))
        return answer


def test_a_page_cannot_put_attributes_of_its_own_on_the_sheet(app: FirmFinds):
    """Regression (security cycle, 2026-11-15): with a hover quote ending in "href=", the
    words after the next quotation mark in the brief became attributes of the citation
    link. Chromium and Firefox both built the link with an onmouseover handler, and only
    the script policy kept it from running."""
    app.site.search = PlantedSearch()
    app.site.llm = QuotingLLM()
    app.open()

    app.build_sheet()

    quoted = app.pack.locator(f'a.citation[data-quote="{PLANTED_LINE}"]')
    expect(quoted.first).to_be_attached()
    not_the_briefs_own = app.pack.evaluate(
        """(brief, allowed) => [...brief.querySelectorAll("*")].flatMap((element) =>
            element.getAttributeNames().filter((name) => !allowed.includes(name))
                .map((name) => `${element.tagName.toLowerCase()} ${name}`))""",
        sorted(ALLOWED_ATTRIBUTES),
    )
    assert not_the_briefs_own == []
    line = app.pack.get_by_role("listitem").filter(
        has_text=re.compile(r"^Acme sells monitoring software\.")
    )
    expect(line.first).to_have_text(re.compile(r"^Acme sells monitoring software\.\s*\[\d+\]$"))


OLD_BRIEF = (
    "<h2>TL;DR</h2><ul><li>Acme sells pumps. "
    '<a class="citation" href="https://ok.example/a" target="_blank" rel="noopener noreferrer" '
    'data-source="1" data-quote="q" onmouseover="alert(1)" style="color:red">[1]</a></li>'
    '<li><a href="javascript:alert(1)">Book a call</a> <img src="https://evil.example/x.png">'
    '<span class="dashboard-dialog" id="toast">today</span></li></ul>'
    '<script>window.planted = true</script><iframe src="https://evil.example"></iframe>'
    '<form action="https://evil.example"><input name="password"></form>'
)


def test_a_sheet_saved_with_unsafe_html_is_cleaned_before_it_is_shown(app: FirmFinds):
    """A saved sheet keeps the HTML made when it was saved, in the account or in this
    browser, so a fix to the server's HTML step never reached it. The page cleans every
    sheet itself (security cycle, 2026-11-15)."""
    app.open()
    app.page.evaluate(
        """html => localStorage.setItem("firmfinds.prepPacks", JSON.stringify([{
            key: "acme|intern", company: "Acme", role: "Intern", title: "Intern at Acme",
            html, markdown: "", sources: {}, savedAt: new Date().toISOString(),
        }]))""",
        OLD_BRIEF,
    )
    app.open()

    app.prep_packs.get_by_role("button", name=re.compile("^Intern · Acme")).click()

    expect(app.pack).to_contain_text("Acme sells pumps. [1]")
    expect(app.pack).to_contain_text("Book a call today")
    left = app.pack.evaluate(
        """(brief, allowed) => [...brief.querySelectorAll("*")].flatMap((element) =>
            element.getAttributeNames().filter((name) => !allowed.includes(name))
                .map((name) => `${element.tagName.toLowerCase()} ${name}`))""",
        sorted(ALLOWED_ATTRIBUTES),
    )
    assert left == []
    expect(app.pack.locator("script, img, iframe, form, input")).to_have_count(0)
    expect(app.pack.get_by_role("link", name="Book a call")).to_have_attribute("href", "#")
    expect(app.pack.locator("span")).not_to_have_attribute("class", "dashboard-dialog")
    expect(app.pack.locator("a.citation")).to_have_attribute("data-quote", "q")
    assert app.page.evaluate("window.planted") is None
