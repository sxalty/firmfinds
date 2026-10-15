"""Finding the parts of a source that relate to a claim.

Used for the hover quote under a citation (one sentence) and for the fact-checker
(a few passages with their neighboring sentences, so the checker reads the relevant
part of each source rather than whole pages).
"""

import re

WORD = re.compile(r"[a-z]{4,}|\d[\d.,]*\d|\d")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
MAX_QUOTE_CHARS = 240
MAX_PASSAGE_CHARS = 700


def words(text: str) -> set[str]:
    return set(WORD.findall(text.lower()))


def sentences(content: str) -> list[str]:
    return [s.strip() for s in SENTENCE_END.split(content) if s.strip()]


def supporting_quote(claim: str, content: str) -> str | None:
    """The sentence in a source that shares the most words and numbers with a claim."""
    claim_words = words(claim)
    best, best_score = None, 1
    for sentence in sentences(content):
        score = len(claim_words & words(sentence))
        if score > best_score:
            best, best_score = sentence, score
    if best and len(best) > MAX_QUOTE_CHARS:
        best = best[:MAX_QUOTE_CHARS].rsplit(" ", 1)[0] + "…"
    return best


def passages(claim: str, content: str, count: int = 3) -> list[str]:
    """The `count` best-matching sentences, each with the sentences around it, in
    source order. Neighbors matter: a figure is often in the sentence after its subject."""
    found = sentences(content)
    claim_words = words(claim)
    scored = sorted(((len(claim_words & words(s)), i) for i, s in enumerate(found)), reverse=True)
    picked = sorted({i for score, i in scored[:count] if score > 0})
    result = []
    for i in picked:
        text = " ".join(found[max(0, i - 1) : i + 2])
        result.append(text[:MAX_PASSAGE_CHARS])
    return result
