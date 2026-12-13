"""Checks on text that visitors type, finding emails in text, and finding the same words in
two texts."""

import re
import unicodedata

# Bounded, so a hostile page can't make matching slow (each part has a length limit).
EMAIL_PATTERN = re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}")

# Characters that make the text after them read in the other direction, so a name on
# the dashboard could pretend to be something else ("Acme" + U+202E + "gnp.exe" shows as
# "Acmeexe.png").
DIRECTION_OVERRIDES = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def has_control_characters(text: str) -> bool:
    """Terminal codes (ESC), NUL (Postgres can't store it), other control characters (tabs
    and newlines too), and direction overrides. Where tabs and newlines are allowed, the
    caller tidies them into spaces first."""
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
    stemmer, measured no better on a test set (68 of 71 lines either way) and keeps
    "settlement" whole."""
    if not word.isalpha():
        return word
    for suffix, replacement in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)] + replacement
            break
    return word[:-1] if word.endswith("e") and len(word) > 4 else word


PLAIN_KINDS = {"Pd": "-", "Zs": " ", "Cf": ""}  # dashes, spaces, characters no one sees


def plain_mark(mark: str) -> str:
    """A mark's plain form, worked out from Unicode's own name and class for it."""
    name = unicodedata.name(mark, "")
    if "QUOTATION MARK" in name:
        return "'" if "SINGLE" in name else '"'
    return "-" if name == "MINUS SIGN" else PLAIN_KINDS.get(unicodedata.category(mark), mark)


# Curly quotes, every dash and the like, for str.translate: a page and the AI may write the
# same words with different marks. Made once, of only the marks that change, so a long page
# stays quick. Characters past 0x10000 are emoji and rare scripts.
PLAIN_MARKS = {n: plain for n in range(0x10000) if (plain := plain_mark(chr(n))) != chr(n)}


def normal(text: str) -> str:
    return " ".join(text.translate(PLAIN_MARKS).casefold().split())


def on_page(value: str, page: str) -> bool:
    """Whether the page holds these words, whatever their case, spacing and marks."""
    return bool(normal(value)) and normal(value) in normal(page)
