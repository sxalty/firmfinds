"""Finding the parts of a source that relate to a claim.

Used for the hover quote under a citation (one sentence) and for the fact-checker
(a few passages with their neighboring sentences, so the checker reads the relevant
part of each source rather than whole pages).
"""

import re

from firmfinds.core.chunks import bm25, tokens

SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
MAX_QUOTE_CHARS = 240
MAX_PASSAGE_CHARS = 700


def sentences(content: str) -> list[str]:
    return [s.strip() for s in SENTENCE_END.split(content) if s.strip()]


def meaningful(text: str) -> set[str]:
    """Words of 4+ letters, numbers, figures, and emails: what two texts must share for
    one to quote the other ("acme" and "2026" count; "of" and "us" don't)."""
    return {t for t in tokens(text) if len(t) >= 4 or t[0].isdigit() or t[0] in "~@"}


def supporting_quote(claim: str, content: str) -> str | None:
    """The sentence in a source that best matches a claim by BM25, sharing at least 2
    meaningful words with it."""
    found = sentences(content)
    claim_words = meaningful(claim)
    best, best_score = None, 0.0
    for sentence, score in zip(found, bm25(claim, found), strict=True):
        if len(claim_words & meaningful(sentence)) > 1 and score > best_score:
            best, best_score = sentence, score
    if best and len(best) > MAX_QUOTE_CHARS:
        best = best[:MAX_QUOTE_CHARS].rsplit(" ", 1)[0] + "…"
    return best


def passages(claim: str, content: str, count: int = 3) -> list[str]:
    """The `count` best-matching sentences by BM25 (core/chunks.py), each with the
    sentences around it, in source order. Neighbors matter: a figure is often in the
    sentence after its subject. BM25 found 14/14 facts in evals/retrieval_cases.json,
    against 11/14 for the rare-shared-words score that hover quotes still use."""
    found = sentences(content)
    scored = bm25(claim, found)
    best = sorted(range(len(found)), key=lambda i: -scored[i])[:count]
    picked = sorted(i for i in best if scored[i] > 0)
    result = []
    for i in picked:
        text = " ".join(found[max(0, i - 1) : i + 2])
        result.append(text[:MAX_PASSAGE_CHARS])
    return result
