"""Brief text comes from web pages and the AI, so it may carry HTML or script (pentest,
2026-10-31). The page puts the brief's HTML in with innerHTML, so the server's output may
hold only the tags it makes itself, and only https:// or in-page links."""

from html.parser import HTMLParser

import pytest

from firmfinds.accounts.saved_items import BadSaved, clean_job
from firmfinds.web.app import brief_html

# What brief_html itself writes; anything else came from the text.
ALLOWED_ATTRIBUTES = {
    "href",
    "target",
    "rel",
    "class",
    "id",
    "title",
    "type",
    "tabindex",
    "data-source",
    "data-quote",
    "data-copy",
    "data-tip",
}


class Attributes(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple[str, str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        self.found.extend((tag, name, value) for name, value in attrs)


def attributes(fragment: str) -> list[tuple[str, str, str | None]]:
    parser = Attributes()
    parser.feed(fragment)
    return parser.found


HOSTILE_LINES = [
    # A bare address inside a Markdown link's address or title used to be turned into a
    # second link inside the attribute, so its quote ended the attribute early and the
    # rest of the address became a live event handler (browsers read
    # <a href="#"https://x/onmouseover=... as an onmouseover attribute).
    "[x](https://x/onmouseover=onerror=alert;throw/1///)",
    '[x](https://ok.example "https://x/onfocus=alert;// autofocus")',
    "[https://a.example](https://b.example/onclick=alert;//)",
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt:alert(1))",
    "[x](&#106;avascript:alert(1))",
    "[x](data:text/html,<script>alert(1)</script>)",
    "[x](//evil.example)",
    "[x](java\tscript:alert(1))",
    '[x](https://ok.example" onmouseover="alert(1))',
    "<svg onload=alert(1)>",
    "<math><mtext><img src=x onerror=alert(1)>",
    "![i](https://evil.example/x.png)",
    'see https://a.example/"onmouseover="alert(1)',
    "`<img src=x onerror=alert(1)>`",
    'a@b.example" onclick="x',
    # A source number inside a link's address or title used to become a citation link
    # inside the attribute, whose quotes ended it early (security cycle, 2026-11-09).
    '[x](https://a.example "t[1]u")',
    "[x](https://a.example/[1])",
    "[x]([1])",
]


@pytest.mark.parametrize("line", HOSTILE_LINES)
def test_hostile_brief_text_never_adds_attributes_or_unsafe_links(line):
    markdown = f"## TL;DR\n- {line} [1]\n\n## Sources\n[1] Title — https://ok.example/a · d\n"

    found = attributes(brief_html(markdown)["html"])

    assert all(name in ALLOWED_ATTRIBUTES for _, name, _ in found), found
    hrefs = [value or "" for _, name, value in found if name == "href"]
    assert all(href.startswith(("https://", "#")) for href in hrefs), hrefs
    assert all(
        tag in {"a", "h2", "ul", "li", "p", "button", "span", "strong", "ol", "code"}
        for tag, _, _ in found
    )


def test_bare_addresses_in_the_text_still_become_links():
    markdown = (
        "## TL;DR\n- See https://acme.example/news for more [1]\n\n## Sources\n"
        "[1] Title — https://ok.example/a · d\n"
    )

    html = brief_html(markdown)["html"]

    assert '<a href="https://acme.example/news" target="_blank"' in html


@pytest.mark.parametrize(
    "url",
    ["http://jobs.example/1", "javascript:alert(1)", "data:text/html,x", "//jobs.example/1"],
)
def test_a_saved_job_keeps_only_an_https_address(url):
    """Saved jobs open from the Menu as links; only https:// links are shown anywhere."""
    with pytest.raises(BadSaved):
        clean_job({"title": "Analyst", "company": "Acme", "location": "Remote", "url": url})


def test_a_source_number_in_a_links_text_does_not_put_a_link_inside_a_link():
    markdown = (
        "## TL;DR\n- [see [1]](https://a.example) and after [1]\n\n## Sources\n"
        "[1] Title — https://ok.example/a · d\n"
    )

    html = brief_html(markdown)["html"]

    assert '<a href="https://a.example">see [1]</a>' in html
    assert html.count('class="citation"') == 1
