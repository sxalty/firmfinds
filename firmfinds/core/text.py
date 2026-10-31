"""Checks on text that visitors type, and finding emails in text."""

import re
import unicodedata

# Bounded, so a hostile page can't make matching slow (each part has a length limit).
EMAIL_PATTERN = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}")

# Characters that make the text after them read in the other direction, so a name on
# the dashboard could pretend to be something else ("Acme" + U+202E + "gnp.exe" shows as
# "Acmeexe.png").
DIRECTION_OVERRIDES = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def has_control_characters(text: str) -> bool:
    """Terminal codes (ESC), NUL (Postgres can't store it), other control characters, and
    direction overrides (pentest, 2026-10-31). Tabs and newlines are tidied into spaces
    before this is asked, so they don't count."""
    return any(
        unicodedata.category(character) == "Cc" or character in DIRECTION_OVERRIDES
        for character in text
    )
