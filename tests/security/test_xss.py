"""Brief text comes from web pages and the AI, so it may carry HTML or script (pentest,
2026-10-31). The page puts the brief's HTML in with innerHTML, so the server's output may
hold only the tags it makes itself, and only https:// or in-page links."""

from html.parser import HTMLParser

import pytest

from firmfinds.accounts.saved_items import BadSaved, clean_job
from firmfinds.web import app as web
from firmfinds.web.app import SAMPLE_BRIEF, brief_html, only_safe_html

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


class Parts(HTMLParser):
    """Every tag with its attributes, and the text, in order: what a browser builds from."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple] = []

    def handle_starttag(self, tag, attrs):
        self.found.append(("open", tag, tuple(attrs)))

    def handle_endtag(self, tag):
        if tag not in ("br", "hr"):  # written "<br />" or "<br>": the same tag
            self.found.append(("close", tag))

    def handle_data(self, data):
        if self.found and self.found[-1][0] == "text":
            data = self.found.pop()[1] + data
        self.found.append(("text", data))


def parts(fragment: str) -> list[tuple]:
    parser = Parts()
    parser.feed(fragment)
    parser.close()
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
    # The last step used to rewrite href="…" wherever it found one. After a title ending
    # in "href=", it took the title's closing quotation mark for the start of an address,
    # read on to the next quotation mark in the text, and left the words after that one
    # as attributes of the link (security cycle, 2026-11-15).
    '[a" onmouseover=alert(1) b](https://evil.example "t href=")',
    '[a](https://evil.example "t href=") said "hello" onmouseover=alert(1) style=color:red',
    'the tag href="x" onmouseover=alert(1)',
    'look href="',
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


def test_a_page_line_ending_in_href_cannot_turn_the_briefs_text_into_attributes():
    """A citation's hover quote is a sentence from its page. One ending in "href=" made the
    last step read on from the quote's closing mark to the next quotation mark in the
    brief, and the words after that became attributes of the citation link: a hostile page
    needed no help from the AI but a quoted name in a later line (security cycle,
    2026-11-15; an onmouseover attribute reached Chromium and Firefox, where only the
    script policy stopped it)."""
    markdown = (
        "## TL;DR\n- Acme sells widgets to large retailers [1]\n"
        '- Its product is called "Widget" onmouseover=alert(1) style=color:red suite [2]\n\n'
        "## Sources\n[1] Acme news — https://ok.example/a · d\n"
        "[2] Other — https://ok.example/b · d\n"
    )
    page = "Intro.\nAcme sells widgets to large retailers href=\nMore text here."

    html = brief_html(markdown, {"https://ok.example/a": page})["html"]

    found = attributes(html)
    assert all(name in ALLOWED_ATTRIBUTES for _, name, _ in found), found
    assert 'data-quote="Acme sells widgets to large retailers href="' in html
    assert html.count('class="citation"') == 2  # both lines keep their own citation
    assert '"Widget" onmouseover=alert(1) style=color:red suite' in html  # as text


def test_href_and_a_quotation_mark_in_the_text_leave_the_citations_alone():
    """Text holding href=" used to take everything up to the next quotation mark with it,
    the start of the citation link included, so the link's inside showed as text."""
    markdown = (
        '## TL;DR\n- look href=" [1] and "more" [2]\n\n## Sources\n'
        "[1] Title — https://ok.example/a · d\n[2] Other — https://ok.example/b · d\n"
    )

    html = brief_html(markdown)["html"]

    assert 'look href=" <a class="citation" href="https://ok.example/a"' in html
    assert html.count('class="citation"') == 2


@pytest.mark.parametrize(
    ("unsafe", "safe"),
    [
        ('<p onclick="x()">Hi</p>', "<p>Hi</p>"),
        (
            '<a href="https://ok.example" onmouseover="x()" style="color:red">a</a>',
            '<a href="https://ok.example">a</a>',
        ),
        ('<a href="javascript:alert(1)">a</a>', '<a href="#">a</a>'),
        ('<a href=" https://ok.example">a</a>', '<a href="#">a</a>'),
        # A browser uses an attribute's first value and ignores a repeat.
        (
            '<a href="https://ok.example" href="javascript:x()">a</a>',
            '<a href="https://ok.example">a</a>',
        ),
        ('<a href="javascript:x()" href="https://ok.example">a</a>', '<a href="#">a</a>'),
        ('<a class="citation" target="_top" rel="opener">a</a>', '<a class="citation">a</a>'),
        ("<script>alert(1)</script>", "alert(1)"),
        ('<img src="https://evil.example/x.png" onerror="x()">', ""),
        ('<iframe src="https://evil.example"></iframe><form action="/x"><input></form>', ""),
        ("<svg onload=alert(1)><style>p{color:red}</style>", "p{color:red}"),
        ('<span class="tag tone-ai" id="tip">x</span>', '<span class="tag tone-ai">x</span>'),
        ('<span class="tag dashboard-dialog">x</span>', "<span>x</span>"),
        ('<li id="src-3">x</li><li id="sign-in-dialog">y</li>', '<li id="src-3">x</li><li>y</li>'),
        (
            '<button type="submit" class="copy" formaction="/x">x</button>',
            '<button class="copy">x</button>',
        ),
        (
            "<p>5 &lt; 6 &amp; &quot;so on&quot;<br />next</p>",
            '<p>5 &lt; 6 &amp; "so on"<br>next</p>',
        ),
        ('<a title="&quot; onfocus=&quot;x()">a</a>', '<a title="&quot; onfocus=&quot;x()">a</a>'),
    ],
)
def test_only_what_a_brief_is_made_of_is_written_out(unsafe, safe):
    assert only_safe_html(unsafe) == safe


EVERY_PART = """# Acme

acme.example · Brief generated 2026-11-15

## TL;DR

- Acme sells widgets to large retailers [1]
- Acme's `pump` line is *new* and **strong** [1][2] **⚠ Partly confirmed**

## Financial transparency

**What this means (analysis):** Revenue is growing.

- **Reported:** Revenue: $1.2 billion in 2025 [1]
- **Estimate:** Valuation: $9 billion (date not stated; may be outdated) [2]
- **Not found in sources:** Funding: not found in the sources checked
- **⚠ Sources conflict:** Profitability: two figures [1][2]
- **⚠ May be outdated:** Cash: $3 billion [2]
- **Analysis:** Margins could widen [1]

## People to know

- Jane Doe, former CEO (may be outdated) [1] · Email: jane.doe@acme.example [2]

## How to reach them

- **Sales:**
    - Sales line: +1 866 329 4466 (press 1 when it answers) [2]
    - Email: sales@acme.example [2]
- **Main contact:** Hotline (Egypt): 19021 [2]

See https://acme.example/contact for more.

## Questions to ask

1. How is the pump line doing?

---

## Sources

[1] Acme "results" & more — https://acme.example/q2?a=1&b=2 · official company site
[2] Contact — https://acme.example/contact · published 2026-09-01
"""
PAGES = {
    "https://acme.example/q2?a=1&b=2": 'Acme sells widgets to large "retailers" <b>worldwide</b>.',
    "https://acme.example/contact": "Acme's pump line is new and strong.",
}


@pytest.mark.parametrize(
    ("markdown", "contents"),
    [(EVERY_PART, PAGES), (SAMPLE_BRIEF.read_text(), {})],
    ids=["every part a brief can have", "the AMD sample brief"],
)
def test_the_rebuild_keeps_everything_a_brief_writes_itself(monkeypatch, markdown, contents):
    """The lists of what's allowed must name every tag, attribute, and class brief_html
    writes, or a label loses its color or a citation its hover quote. Checked against the
    same HTML with the last step switched off."""
    rebuilt = brief_html(markdown, contents)["html"]
    monkeypatch.setattr(web, "only_safe_html", lambda fragment: fragment)
    before = brief_html(markdown, contents)["html"]

    assert parts(rebuilt) == parts(before)
    assert 'class="citation"' in rebuilt and "<h2>Sources</h2>" in rebuilt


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
