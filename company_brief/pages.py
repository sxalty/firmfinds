"""Turns extracted web pages into readable text for the analysts.

Extracted pages start with navigation menus, which would fill the analysts'
reading limit before the article begins. Menus are short lines of links, so
we keep sentences, headings, and number tables, and drop the rest.

Contact details are the exception: email addresses and professional profile
links are kept even on short lines, so the People analyst can cite them. For
company lists (discovery), links to other websites can be kept too: menus link
within their own site, while a list of companies links out to each one.
"""

import re
from functools import partial

from company_brief.urls import domain_of

IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# A link's URL may contain one level of parentheses, e.g. Wikipedia's ".../Mercury_(planet)".
LINK = re.compile(r"\[([^\]]*)\]\(((?:[^()]+|\([^()]*\))*)\)")
MIN_WORDS_PER_LINE = 8
# How much of each page the analysts and reviewer read.
MAX_SOURCE_CHARS = 6000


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
    return len(line.split()) >= MIN_WORDS_PER_LINE


def readable_text(markdown: str, limit: int, page_url: str | None = None) -> str:
    """Clean page text. Pass page_url to keep links to other websites (company lists)."""
    page_domain = domain_of(page_url) if page_url else None
    text = LINK.sub(partial(keep_link, page_domain=page_domain), IMAGE.sub("", markdown))
    lines = (line.strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line and is_content_line(line))[:limit]
