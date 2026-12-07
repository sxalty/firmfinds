"""Pages read by the app itself, never by Tavily (research/page_reader.py)."""

import urllib.error

from firmfinds.core.pages import html_to_markdown, readable_text
from firmfinds.core.run_log import StepRecord
from firmfinds.research.page_reader import OwnPageReader

ARTICLE = "<p>" + "Acme builds rockets for small satellites and ships to twelve countries. " * 8
PAGES = {
    "https://acme.example/robots.txt": "User-agent: *\nDisallow: /private",
    "https://acme.example/about": f"<html><body><h1>About</h1>{ARTICLE}</body></html>",
    "https://acme.example/private/team": f"<html><body>{ARTICLE}</body></html>",
    "https://acme.example/app": "<html><body><div id='root'></div></body></html>",
}


def fake_site(url: str) -> tuple[str, str]:
    if url.startswith("https://down.example"):
        raise urllib.error.URLError("unreachable")
    if url not in PAGES:
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    return url, PAGES[url]


class PaidReads:
    """Tavily, recording which pages it was asked to read."""

    def __init__(self):
        self.asked: list[str] = []

    def search(self, query, step):
        return []

    def extract(self, urls, step):
        self.asked += urls
        step.credits += 1
        return dict.fromkeys(urls, "# From Tavily")


def test_pages_we_can_read_are_free_and_tavily_never_reads_the_rest():
    paid = PaidReads()
    step = StepRecord("5 extract_sources")
    urls = [
        "https://acme.example/about",  # read free
        "https://acme.example/private/team",  # robots.txt says no
        "https://acme.example/app",  # almost no text without JavaScript
        "https://acme.example/report.pdf",  # a PDF
        "https://down.example/news",  # doesn't open
    ]

    pages = OwnPageReader(paid, get=fake_site).extract(urls, step)

    assert list(pages) == ["https://acme.example/about"]  # the rest keep their snippets
    assert "Acme builds rockets" in readable_text(pages["https://acme.example/about"], 10_000)
    assert paid.asked == [] and step.credits == 0  # reading a page costs no credits


def test_html_becomes_the_markdown_the_cleaner_expects():
    html = (
        "<html><head><script>track()</script></head><body><nav><a href='/'>Home</a></nav>"
        "<h2>Jane Doe</h2><p>Chief Executive Officer</p><ul><li>Founded in 2015.</li></ul>"
        "<footer><a href='mailto:sales@acme.example'>sales@acme.example</a></footer></body></html>"
    )

    markdown = html_to_markdown(html, "https://acme.example/team")

    assert "track()" not in markdown
    assert "## Jane Doe\nChief Executive Officer\n- Founded in 2015." in markdown
    assert "[Home](https://acme.example/)" in markdown  # links made absolute


def test_an_articles_sidebar_and_footer_are_dropped():
    # The first try kept whole pages, and a Notion brief took Cursor's CEO from one.
    paragraph = "Acme opened a factory in Denver to build rockets for small satellites. "
    html = (
        "<html><body><nav><a href='/'>Home</a></nav><article><h1>Acme opens a factory</h1>"
        + "".join(f"<p>{paragraph}It is the company's {n}th site.</p>" for n in range(8))
        + "</article><aside><h3>Related stories</h3><ul>"
        "<li><a href='/x'>Cursor CEO Michael Truell on the next AI editor</a></li></ul></aside>"
        "<footer>Press: press@acme.example</footer></body></html>"
    )
    pages = {"https://news.example/robots.txt": "", "https://news.example/acme-factory": html}

    def site(url):
        if url not in pages:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return url, pages[url]

    text = OwnPageReader(PaidReads(), get=site).extract(
        ["https://news.example/acme-factory"], StepRecord("x")
    )["https://news.example/acme-factory"]

    assert "factory in Denver" in text
    assert "Michael Truell" not in text
    assert "press@acme.example" not in text


def test_a_sites_about_page_is_kept_whole():
    # Not an article: Trafilatura dropped Datadog's leaders and awards from such pages.
    html = (
        "<html><body><h1>About Acme</h1>" + ARTICLE[3:] + "</p>"
        "<div class='card'><h3>Jane Doe</h3><p>Chief Executive Officer</p></div>"
        "<div class='card'><h3>Ravi Rao</h3><p>Chief Financial Officer</p></div></body></html>"
    )
    pages = {"https://acme.example/robots.txt": "", "https://acme.example/about": html}

    text = OwnPageReader(PaidReads(), get=lambda url: (url, pages[url])).extract(
        ["https://acme.example/about"], StepRecord("x")
    )["https://acme.example/about"]

    assert "Jane Doe" in text and "Ravi Rao" in text and "Chief Financial Officer" in text


def test_a_page_that_leaves_out_the_end_of_its_head_still_has_its_text():
    # Regression: everything after "<head>" was skipped until "</head>", which HTML5 lets
    # a page leave out, so such a homepage read as empty and was dropped from the brief.
    html = (
        "<html><head><title>Acme</title><style>p {}</style>"
        "<body><h1>Acme builds routers</h1><p>Acme makes routers for schools.</p></body>"
    )
    markdown = html_to_markdown(html, "https://acme.example/")

    assert markdown == "# Acme builds routers\nAcme makes routers for schools."
