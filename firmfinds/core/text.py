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


# Word endings stem() takes off, first match only ("ation" -> "ate": "valuation" and
# "valuate" meet). It aims at a word's own forms; "acquired" and "acquisition" stay apart.
SUFFIXES = (
    ("ments", ""),
    ("ment", ""),
    ("ations", "ate"),
    ("ation", "ate"),
    ("sions", "d"),  # expansion -> expand
    ("sion", "d"),
    ("ings", ""),
    ("ing", ""),
    ("ies", "y"),
    ("ied", "y"),
    ("ed", ""),
    ("es", ""),
    ("s", ""),
)


def stem(word: str) -> str:
    """A word without its ending, so "settled" matches "settlement" and "expanding"
    matches "expansion": the first suffix that leaves at least 4 letters, then a final
    "e". Numbers, figures (~128) and emails are kept as they are. Snowball, the usual
    stemmer, measured no better on the test set (68 of 71 lines either way) and keeps
    "settlement" whole."""
    if not word.isalpha():
        return word
    for suffix, replacement in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)] + replacement
            break
    return word[:-1] if word.endswith("e") and len(word) > 4 else word
