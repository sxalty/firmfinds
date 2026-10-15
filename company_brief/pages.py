"""Turns extracted web pages into readable text for the analysts.

Extracted pages start with navigation menus, which would fill the analysts'
reading limit before the article begins. Menus are short lines of links, so
we keep sentences, headings, and number tables, and drop the rest.

Contact details are the exception: email addresses and professional profile
links are kept even on short lines, so the People analyst can cite them. For
company lists (discovery), links to other websites can be kept too: menus link
within their own site, while a list of companies links out to each one.

Repeated paragraphs are dropped: Datadog's About page printed every bio twice, which
used half of the reading limit and cut off the later leaders. A short line right under
a heading is kept, because that is where pages put a person's title ("## Sara Varni",
then "Chief Marketing Officer"); dropping it as a menu hid every leader's title.
Short lines with a date are kept for the same reason: a press release's date is
often on a line of its own.
"""

import re
from functools import partial

from company_brief.urls import domain_of

IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# A link's URL may contain one level of parentheses, e.g. Wikipedia's ".../Mercury_(planet)".
LINK = re.compile(r"\[([^\]]*)\]\(((?:[^()]+|\([^()]*\))*)\)")
MIN_WORDS_PER_LINE = 8
LIST_MARKERS = ("*", "-", "+", "#", "|", "[")
# How much of each page the analysts and reviewer read.
MAX_SOURCE_CHARS = 6000
# "April 2, 2026", "Mar 05, 2026", "25 May 2023", "2026-04-02". Press releases put their
# date on a short line of its own, which the menu filter used to drop.
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
DATE = re.compile(
    rf"\b{MONTH} \d{{1,2}},? \d{{4}}\b|\b\d{{1,2}} {MONTH} \d{{4}}\b|\b\d{{4}}-\d{{2}}-\d{{2}}\b",
    re.IGNORECASE,
)


CONTACT_HINTS = ("@", "linkedin.com/in/")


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
    return len(line.split()) >= MIN_WORDS_PER_LINE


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
        if is_content_line(line) or is_title_line(line, previous):
            # Drop repeated paragraphs, but not short lines: two people can share a title.
            if len(line.split()) < MIN_WORDS_PER_LINE or line not in seen:
                kept.append(line)
                seen.add(line)
        previous = line
    return "\n".join(kept)[:limit]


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
