"""Turns extracted web pages into readable text for the analysts.

Extracted pages start with navigation menus, which would fill the analysts'
reading limit before the article begins. Menus are short lines of links, so
we keep sentences, headings, and number tables, and drop the rest.

Contact details are the exception: email addresses and professional profile
links are kept even on short lines, so the People analyst can cite them.
"""

import re

IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
LINK = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")
MIN_WORDS_PER_LINE = 8
# How much of each page the analysts and reviewer read.
MAX_SOURCE_CHARS = 6000


CONTACT_HINTS = ("@", "linkedin.com/in/")


def keep_link(match: re.Match) -> str:
    """Replace a link with its text, but keep mailto: emails and profile URLs."""
    text, url = match.group(1), match.group(2)
    if url.startswith("mailto:"):
        return f"{text} ({url.removeprefix('mailto:').split('?')[0]})"
    if "linkedin.com/in/" in url:
        return f"{text} ({url})"
    return text


def is_content_line(line: str) -> bool:
    if any(hint in line for hint in CONTACT_HINTS):
        return True
    if line.startswith("#"):
        return len(line.split()) >= 3
    if "|" in line and any(char.isdigit() for char in line):
        return True  # a row of a financial table
    return len(line.split()) >= MIN_WORDS_PER_LINE


def readable_text(markdown: str, limit: int) -> str:
    text = LINK.sub(keep_link, IMAGE.sub("", markdown))
    lines = (line.strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line and is_content_line(line))[:limit]
