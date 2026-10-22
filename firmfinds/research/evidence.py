"""Finding the parts of a source that relate to a claim.

Used for the hover quote under a citation (one sentence) and for the fact-checker
(a few passages with their neighboring sentences, so the checker reads the relevant
part of each source rather than whole pages).
"""

import re
from collections import Counter

WORD = re.compile(r"[a-z]{4,}|\d[\d.,]*\d|\d")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
MAX_QUOTE_CHARS = 240
MAX_PASSAGE_CHARS = 700


def words(text: str) -> set[str]:
    return set(WORD.findall(text.lower()))


def sentences(content: str) -> list[str]:
    return [s.strip() for s in SENTENCE_END.split(content) if s.strip()]


def scores(claim: str, found: list[str]) -> list[float]:
    """How well each sentence matches the claim. A shared word counts more when few
    sentences contain it: on a leadership page "chief" and "officer" are everywhere, so
    without this a CEO claim matched other people's bios instead of the CEO's."""
    claim_words = words(claim)
    sentence_words = [words(sentence) & claim_words for sentence in found]
    frequency = Counter(word for shared in sentence_words for word in shared)
    return [sum(1 / frequency[word] for word in shared) for shared in sentence_words]


def supporting_quote(claim: str, content: str) -> str | None:
    """The sentence in a source that best matches a claim (at least 2 shared words)."""
    found = sentences(content)
    claim_words = words(claim)
    best, best_score = None, 0.0
    for sentence, score in zip(found, scores(claim, found), strict=True):
        if len(claim_words & words(sentence)) > 1 and score > best_score:
            best, best_score = sentence, score
    if best and len(best) > MAX_QUOTE_CHARS:
        best = best[:MAX_QUOTE_CHARS].rsplit(" ", 1)[0] + "…"
    return best


def passages(claim: str, content: str, count: int = 3) -> list[str]:
    """The `count` best-matching sentences, each with the sentences around it, in
    source order. Neighbors matter: a figure is often in the sentence after its subject."""
    found = sentences(content)
    scored = sorted(((score, i) for i, score in enumerate(scores(claim, found))), reverse=True)
    picked = sorted({i for score, i in scored[:count] if score > 0})
    result = []
    for i in picked:
        text = " ".join(found[max(0, i - 1) : i + 2])
        result.append(text[:MAX_PASSAGE_CHARS])
    return result
