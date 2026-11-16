"""Turns extracted web pages into readable text for the analysts.

Extracted pages start with navigation menus, which would fill the analysts'
reading limit before the article begins. Menus are short lines of links, so
we keep sentences, headings, and number tables, and drop the rest.

Contact details are the exception: email addresses and professional profile
links are kept even on short lines, so the People analyst can cite them. For
company lists (discovery), links to other websites can be kept too: menus link
within their own site, while a list of companies links out to each one.

The whole clean page is kept (up to MAX_PAGE_CHARS); readers see the part that matters
to them through core/chunks.py. Repeated paragraphs are dropped: Datadog's About page
printed every bio twice, which used half of the reading limit and cut off the later
leaders. A short line right under
a heading is kept, because that is where pages put a person's title ("## Sara Varni",
then "Chief Marketing Officer"); dropping it as a menu hid every leader's title.
Short lines with a date or a phone number are kept for the same reason: a press
release's date, or a contact page's "Sales" and its number, are often on lines of
their own.
"""

import re
from functools import partial
from html.parser import HTMLParser
from urllib.parse import urljoin

from firmfinds.core.urls import domain_of

# Each repeat has a limit and gives nothing back: without them a page of "![![![…" was read
# again from every "![", 32 seconds for 400,000 characters, with the server answering
# nobody meanwhile (security cycle, 2026-11-15).
IMAGE = re.compile(r"!\[[^\]\n]{0,500}+\]\([^)\n]{0,2000}+\)")
# A link's URL may contain one level of parentheses, e.g. Wikipedia's ".../Mercury_(planet)".
# Possessive repeats (*+, ++) never backtrack: with plain ones, "[a](" followed by about 40
# characters and no ")" took minutes, so one planted web page could hang a brief
# (attack test, 2026-10-23; SoK: ReDoS, 2024).
# The words of a link hold no "[" and are at most 2,000 characters: read to the page's end
# from every "[", a page of "[[[[…" took two minutes (security cycle, 2026-11-15).
LINK = re.compile(r"\[([^\]\[]{0,2000}+)\]\(((?:[^()]++|\([^()]*+\))*+)\)")
MIN_WORDS_PER_LINE = 8
LIST_MARKERS = ("*", "-", "+", "#", "|", "[")
# How much of each page an analyst or the reviewer reads at once (its best chunks).
MAX_SOURCE_CHARS = 6000
# How much of a page is kept: whole pages, but a 1.4-million-character SEC filing is
# capped so one source can't slow every search through the sources.
MAX_PAGE_CHARS = 100_000
# "April 2, 2026", "Mar 05, 2026", "25 May 2023", "2026-04-02". Press releases put their
# date on a short line of its own, which the menu filter used to drop.
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE = re.compile(
    rf"\b{MONTH} \d{{1,2}},? \d{{4}}\b|\b\d{{1,2}} {MONTH} \d{{4}}\b|\b\d{{4}}-\d{{2}}-\d{{2}}\b",
    re.IGNORECASE,
)


CONTACT_HINTS = ("@", "linkedin.com/in/")
# Loose on purpose: phone styles vary by country ("+33 1 42 68 53 00", "+49 30 12345678",
# "+44 (0)20 7946 0958"). Keeping a short line by mistake costs little; checks.py
# validates every number before it is shown.
PHONE = re.compile(r"\+?\(?\d[\d ()./-]{6,}\d")
MIN_PHONE_DIGITS = 8
# A short hotline after its name ("Hotline: 19021", "Call Center: 16421", Fawry): too
# few digits for PHONE, so the name next to it is what marks it.
HOTLINE = re.compile(r"\b(hotline|call cent(?:er|re))\b[^\d\n]{0,20}(\d{3,6})\b", re.IGNORECASE)


EXTERNAL_LINK_MARK = " ↗ "


def keep_link(match: re.Match, page_domain: str | None = None) -> str:
    """Replace a link with its text, but keep mailto: emails and profile URLs, and, when
    page_domain is given, links to other websites."""
    text, url = match.group(1), match.group(2)
    if url.startswith("mailto:"):
        return f"{text} ({url.removeprefix('mailto:').split('?')[0]})"
    if "linkedin.com/in/" in url:
        return f"{text} ({url})"
    if page_domain and url.startswith("https://") and domain_of(url) != page_domain:
        return f"{text}{EXTERNAL_LINK_MARK}({url})"
    return text


def is_content_line(line: str) -> bool:
    if any(hint in line for hint in (*CONTACT_HINTS, EXTERNAL_LINK_MARK)):
        return True
    if line.startswith("#"):
        return len(line.split()) >= 3
    if "|" in line and any(char.isdigit() for char in line):
        return True  # a row of a financial table
    if DATE.search(line):
        return True  # a publication or event date
    if is_phone_line(line) or HOTLINE.search(line):
        return True
    return len(line.split()) >= MIN_WORDS_PER_LINE


def is_phone_line(line: str) -> bool:
    """A line with a phone number (at least 8 digits), e.g. "866 329-4466 ext. 1"."""
    return any(
        sum(char.isdigit() for char in match.group()) >= MIN_PHONE_DIGITS
        for match in PHONE.finditer(line)
    )


def is_contact_line(line: str) -> bool:
    return any(hint in line for hint in CONTACT_HINTS) or is_phone_line(line)


def readable_text(markdown: str, limit: int, page_url: str | None = None) -> str:
    """Clean page text. Pass page_url to keep links to other websites (company lists)."""
    page_domain = domain_of(page_url) if page_url else None
    text = LINK.sub(partial(keep_link, page_domain=page_domain), IMAGE.sub("", markdown))
    kept: list[str] = []
    seen: set[str] = set()
    previous = ""
    for line in (line.strip() for line in text.splitlines()):
        if not line:
            continue
        if is_contact_line(line) and previous and is_label(previous) and previous not in kept:
            kept.append(previous)  # "Sales" above its phone number says whose line it is
        worth_keeping = is_content_line(line) or is_title_line(line, previous)
        # Drop repeated paragraphs, but not short lines: two people can share a title.
        repeated_paragraph = len(line.split()) >= MIN_WORDS_PER_LINE and line in seen
        if worth_keeping and not repeated_paragraph:
            kept.append(line)
            seen.add(line)
        previous = line
    return "\n".join(kept)[:limit]


def is_label(line: str) -> bool:
    """A short line such as "Sales" or "Call Us", not a menu item or another contact."""
    short = len(line.split()) <= 4 and not line.startswith(LIST_MARKERS)
    return short and not is_contact_line(line)


def is_title_line(line: str, previous: str) -> bool:
    """A short line right under a heading that is a person's name, like "Chief Marketing
    Officer" under "## Sara Varni"."""
    short = not line.startswith(LIST_MARKERS) and len(line.split()) < MIN_WORDS_PER_LINE
    return short and is_name_heading(previous)


def is_name_heading(line: str) -> bool:
    """'## Sara Varni' or '### Vương Quang Khải': 2-4 capitalized words, no digits."""
    words = line.lstrip("#").split()
    return (
        line.startswith("#")
        and 2 <= len(words) <= 4
        and all(word[0].isupper() for word in words)
        and not any(char.isdigit() for char in line)
    )


# ----- Pages read directly (research/page_reader.py) -----

SKIPPED_TAGS = {"script", "style", "noscript", "svg", "template", "iframe", "head"}
BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "header", "footer", "nav", "aside", "ul",
    "ol", "table", "tr", "blockquote", "address", "figure", "figcaption", "dl", "dt", "dd",
    "form", "details", "summary",
}  # fmt: skip


class MarkdownWriter(HTMLParser):
    """HTML as the Markdown Tavily returns: headings as "#", list items as "-", links as
    [text](url), table cells split by "|", one block per line. Menus and footers are kept,
    as in Tavily's pages: readable_text drops menus, and footers hold contact details."""

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.lines: list[str] = []
        self.line: list[str] = []
        self.skipping = 0
        self.link: str | None = None
        self.link_text: list[str] = []

    def end_line(self, prefix: str = "") -> None:
        text = " ".join("".join(self.line).split())
        if text:
            self.lines.append(text)
        self.line = [prefix] if prefix else []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SKIPPED_TAGS:
            self.skipping += 1
        elif self.skipping:
            return
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.end_line("#" * int(tag[1]) + " ")
        elif tag == "li":
            self.end_line("- ")
        elif tag in BLOCK_TAGS or tag == "br":
            self.end_line()
        elif tag in {"td", "th"}:
            self.line.append(" | ")
        elif tag == "a" and (href := dict(attrs).get("href")):
            self.link, self.link_text = urljoin(self.base_url, href), []

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_TAGS:
            self.skipping = max(0, self.skipping - 1)
        elif self.skipping:
            return
        elif tag == "a" and self.link is not None:
            text = " ".join("".join(self.link_text).split())
            self.line.append(f"[{text}]({self.link})" if text else "")
            self.link = None
        elif tag in BLOCK_TAGS or tag in {"h1", "h2", "h3", "h4", "h5", "h6", "li"}:
            self.end_line()

    def handle_data(self, data: str) -> None:
        if self.skipping:
            return
        (self.link_text if self.link is not None else self.line).append(data)


def html_to_markdown(html: str, base_url: str) -> str:
    writer = MarkdownWriter(base_url)
    writer.feed(html)
    writer.close()
    writer.end_line()
    return "\n".join(writer.lines)
