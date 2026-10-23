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
Short lines with a date or a phone number are kept for the same reason: a press
release's date, or a contact page's "Sales" and its number, are often on lines of
their own.
"""

import re
from functools import partial

from firmfinds.core.urls import domain_of

IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# A link's URL may contain one level of parentheses, e.g. Wikipedia's ".../Mercury_(planet)".
# Possessive repeats (*+, ++) never backtrack: with plain ones, "[a](" followed by about 40
# characters and no ")" took minutes, so one planted web page could hang a brief
# (attack test, 2026-10-23; SoK: ReDoS, 2024).
LINK = re.compile(r"\[([^\]]*+)\]\(((?:[^()]++|\([^()]*+\))*+)\)")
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
# Loose on purpose: phone styles vary by country ("+33 1 42 68 53 00", "+49 30 12345678",
# "+44 (0)20 7946 0958"). Keeping a short line by mistake costs little; checks.py
# validates every number before it is shown.
PHONE = re.compile(r"\+?\(?\d[\d ()./-]{6,}\d")
MIN_PHONE_DIGITS = 8
# Room after the reading limit for contact lines from the rest of a long page.
MAX_CONTACT_CHARS = 600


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
    if is_phone_line(line):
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
    return cut_to_limit(kept, limit)


def cut_to_limit(lines: list[str], limit: int) -> str:
    """The first `limit` characters, plus lines with an email or phone number from the
    part cut off: partner emails are often in the last lines (Datadog's partner guide
    gave partners@ at character 9,272 of 10,555)."""
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    position, extra = 0, []
    for line in lines:
        position += len(line) + 1
        if position > limit and is_contact_line(line):
            extra.append(line)
    tail = "\n".join(extra)[:MAX_CONTACT_CHARS]
    return text[:limit] + ("\n" + tail if tail else "")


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
