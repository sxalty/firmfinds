"""Finding the parts of a source that relate to a claim.

Used for the hover quote under a citation (one sentence) and for the fact-checker
(a few passages with their neighboring sentences, so the checker reads the relevant
part of each source rather than whole pages).
"""

import re

from firmfinds.core.chunks import TITLES, YEAR, bm25, tokens
from firmfinds.core.text import stem

NAME = re.compile(r"\b[A-Z][A-Za-z]+\b")
EVERY_TITLE = frozenset({"chief", "officer"})
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
MAX_QUOTE_CHARS = 240
MAX_PASSAGE_CHARS = 700


def sentences(content: str) -> list[str]:
    return [s.strip() for s in SENTENCE_END.split(content) if s.strip()]


def meaningful(text: str) -> set[str]:
    """Words of 4+ letters, numbers, figures, and emails: what two texts must share for
    one to quote the other ("acme" and "2026" count; "of" and "us" don't)."""
    return {t for t in tokens(text) if len(t) >= 4 or t[0].isdigit() or t[0] in "~@"}


def stems(text: str) -> set[str]:
    """The stems of a text's meaningful words (core/text.py), so "settled" and "settlement"
    count as one word when two texts are compared."""
    return {stem(word) for word in meaningful(text)}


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


def claim_details(claim: str) -> set[str]:
    """What a claim's passages must show: its figures, years, names, and titles, in the
    same form as `tokens` so they can be compared with a passage's."""
    names = {word.lower() for word in NAME.findall(claim)}
    found = tokens(claim)
    details = {
        token
        for token in found
        if token not in TITLES
        and (token.startswith("~") or YEAR.fullmatch(token) or token in names)
    }
    # "CFO" shows as "Chief Financial Officer" too; "chief" and "officer" are in every bio.
    written_out = {word for token in found if token in TITLES for word in TITLES[token].split()}
    return (details | written_out) - EVERY_TITLE


def passages(claim: str, content: str, count: int = 3) -> list[str]:
    """The `count` best-matching sentences by BM25 (core/chunks.py), each with the
    sentences around it, in source order. Neighbors matter: a figure is often in the
    sentence after its subject. BM25 found 14/14 facts in a test set since removed,
    against 11/14 for the rare-shared-words score it replaced here and in hover quotes
    (2026-10-27).

    The query is structured (2026-11-04): each pick favors the passage that shows
    details of the claim not shown yet (claim_details), so one figure, name or date isn't
    left out because several passages match the claim's other words."""
    found = sentences(content)
    scored = bm25(claim, found)
    around = [" ".join(found[max(0, i - 1) : i + 2])[:MAX_PASSAGE_CHARS] for i in range(len(found))]
    shown = [set(tokens(text)) for text in around]
    missing = claim_details(claim)
    bonus = max(scored, default=0)  # one more detail outweighs any difference in match
    candidates = {i for i in range(len(found)) if scored[i] > 0}
    picked: list[int] = []
    while candidates and len(picked) < count:
        best = max(candidates, key=lambda i: (scored[i] + bonus * len(missing & shown[i]), -i))
        picked.append(best)
        candidates.discard(best)
        missing -= shown[best]
    return [around[i] for i in sorted(picked)]
