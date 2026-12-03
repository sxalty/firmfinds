"""The company's name with the capitals the company itself uses.

A brief's title shouldn't just copy the typed name, leaving "nvidia" as "nvidia". Only
capitals are corrected, never the letters: the name is looked for on the company's own
pages and its Wikipedia article, and the spelling written there most often wins ("openai"
-> "OpenAI", "ebay" -> "eBay"). No AI call and no search.
"""

import re
from collections import Counter

# Twice at least, so one shouting heading ("DATADOG") or a typo doesn't decide.
MIN_SIGHTINGS = 2


def spellings_in(name: str, texts: list[str]) -> Counter[str]:
    """How often each way of capitalizing the name is written in the texts. Addresses
    (datadoghq.com, hello@acme.com, /acme) aren't counted: they are lowercase anyway."""
    words = [re.escape(word) for word in name.split()]
    pattern = re.compile(r"(?<![\w@./-])" + r"\s+".join(words) + r"(?![\w-]|\.\w)", re.IGNORECASE)
    return Counter(" ".join(found.split()) for text in texts for found in pattern.findall(text))


def name_as_written(name: str, texts: list[str]) -> str:
    """The name as the texts write it most often. When they don't show it, a name typed
    all in lowercase gets a capital on each word, and any other is kept as typed."""
    seen = spellings_in(name, texts).most_common(1)
    if seen and seen[0][1] >= MIN_SIGHTINGS:
        return seen[0][0]
    if name == name.lower():
        return " ".join(word[:1].upper() + word[1:] for word in name.split())
    return name


def same_letters(name: str, other: str) -> bool:
    """Whether two names differ only in their capitals."""
    return name.casefold() == other.casefold()
