"""Reading web pages ourselves, so page reads never cost Tavily credits.

2026-10-29: Tavily's free plan is 1,000 credits a month, and reading pages cost about
3 of a brief's 14. Reading a page doesn't need Tavily: with the reader the careers pages
use (discovery/websites.py), pages are opened as FirmFinds, only on the public internet,
and only where the site's robots.txt allows it. Pages we can't read (PDFs, sites that
refuse or say no in robots.txt, pages with almost no text without JavaScript) keep their
search snippet; Tavily never reads them ("Sustainability is more important than
slight improvements"; in 6 briefs, about a quarter of the cited sources were such pages).
Searching is unchanged: Tavily still searches.

Articles are reduced to their text with Trafilatura (2026-10-29), as Tavily does:
the first try kept whole pages, sidebars and "related stories" included, and a brief
then mixed in another company (Notion's brief named Cursor's CEO). Contact lines (emails,
phone numbers) anywhere on the page are added back, since footers hold them. A site's
homepage and its about, partners, and contact pages are kept whole: they aren't articles,
and Trafilatura dropped their blocks (Datadog's leaders and awards; measured on 5 briefs,
it kept 89% of the details their bullets cited, whole pages 99%).
"""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import trafilatura

from firmfinds.core.models import SearchQuery, SearchResult
from firmfinds.core.pages import MAX_PAGE_CHARS, html_to_markdown, is_contact_line, readable_text
from firmfinds.core.run_log import StepRecord
from firmfinds.core.search import SearchService
from firmfinds.core.urls import host_of
from firmfinds.discovery.websites import GetText, SiteReader, get_text

# A page with less readable text than this is probably built in the browser (or a
# cookie wall): it keeps its search snippet.
MIN_READABLE_CHARS = 400
MAX_SITES_AT_ONCE = 8
# The paths step 1 reads on the company's own site (research/graph.py PROFILE_PATHS).
SITE_PAGES = {"", "about", "about-us", "company", "partners", "contact", "contact-us"}


def is_site_page(url: str) -> bool:
    """A homepage or about, partners, or contact page, not an article."""
    path = urlparse(url).path.strip("/").lower()
    return path in SITE_PAGES


def page_markdown(html: str, asked: str, landed: str) -> str:
    """Site pages whole; articles as their text, with the page's contact lines. Decided by
    the address asked for: Datadog's /about redirects to a longer address."""
    if is_site_page(asked):
        return html_to_markdown(html, landed)
    return article_markdown(html, landed)


def article_markdown(html: str, url: str) -> str:
    """The page's article as Markdown, plus its contact lines from anywhere on the page."""
    article = trafilatura.extract(
        html, url=url, output_format="markdown", include_tables=True, favor_recall=True
    )
    if not article:
        return ""
    contacts = [
        line
        for line in html_to_markdown(html, url).splitlines()
        if is_contact_line(line) and line not in article
    ]
    return "\n".join([article, *dict.fromkeys(contacts)])


def looks_like_html(page: str) -> bool:
    start = page[:3000].lower()
    return "<html" in start or "<body" in start or "<!doctype html" in start


class OwnPageReader:
    """A search service that searches with Tavily and reads pages itself, for free."""

    def __init__(self, search: SearchService, get: GetText = get_text):
        self.searcher = search
        self.get = get

    def search(self, query: SearchQuery, step: StepRecord) -> list[SearchResult]:
        return self.searcher.search(query, step)

    def extract(self, urls: list[str], step: StepRecord) -> dict[str, str]:
        by_site: dict[str, list[str]] = defaultdict(list)
        for url in urls:
            if not url.lower().split("?")[0].endswith(".pdf"):
                by_site[host_of(url)].append(url)
        read: dict[str, str] = {}
        if by_site:
            with ThreadPoolExecutor(min(MAX_SITES_AT_ONCE, len(by_site))) as pool:
                for pages in pool.map(self.read_site, by_site.values()):
                    read |= pages
        step.free_reads += len(read)
        return read  # pages missing here keep their search snippet

    def read_site(self, urls: list[str]) -> dict[str, str]:
        """One site's pages, read in turn after one look at its robots.txt."""
        reader = SiteReader(self.get, max_pages=len(urls))
        pages = {}
        for url in urls:
            if (found := reader.read(url)) and looks_like_html(found[1]):
                markdown = page_markdown(found[1], url, found[0])
                if len(readable_text(markdown, MAX_PAGE_CHARS)) >= MIN_READABLE_CHARS:
                    pages[url] = markdown
        return pages
