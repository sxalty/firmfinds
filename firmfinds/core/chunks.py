"""Retrieval within a page (RAG part A, 2026-10-27): split a page's clean text into
chunks and find the ones that matter for a question.

Pages used to be cut at 6,000 characters, which hid 74% of the readable text in our
cached pages (annual reports, SEC filings, long leadership pages). Now the whole clean
page is kept (up to MAX_PAGE_CHARS), and each reader sees the part that matters to it:

    chunk_text   ~800-character chunks along headings and paragraphs; a heading starts
                 a chunk, so "## Sara Varni" stays with "Chief Marketing Officer"
    rank         BM25, the standard word-matching score: rare shared words count more,
                 repeats count less, long chunks don't win by size alone
    focus        what a reader sees of a long page: its opening, as before (the
                 first 6,000 characters), plus the best chunk for each of its questions
                 in turn from the rest (2,500 more characters, plus 5% of a longer
                 page's length, up to 5,000), in page order

The opening is kept whole because pages lead with what matters: a first try that chose
every chunk by score let board members' bios (they mention "CEO" and "President" of
other companies) push Datadog's executives out of the People analyst's reading.

Words only, no embeddings (start without them; add them only if measurements show
matches that need meaning). Job-title abbreviations are expanded, so "CFO" also matches
"Chief Financial Officer"; a figure also matches by its first 3 significant digits, so
"$1.28 billion" finds a table's "$1,280" (millions) and "$401.3 million" finds
"401,305" (thousands); an email matches that exact email.

Chosen by measurement on evals/retrieval_cases.json (2026-10-27), over diversity
(MMR), pseudo-relevance feedback, and always keeping a page's last chunk, which did
worse or no better.
"""

import math
import re
from collections import Counter

from firmfinds.core.pages import MAX_SOURCE_CHARS
from firmfinds.core.text import EMAIL_PATTERN

CHUNK_CHARS = 800
RETRIEVED_CHARS = 2500  # best chunks added after a long page's opening (6,000)
MAX_RETRIEVED_CHARS = 5000  # ...growing by 5% of a longer page's length up to this
FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
YEAR = re.compile(r"(?:19|20)\d\d")
MIN_CHUNK_CHARS = 200  # a heading starts a new chunk only after this much text
GAP = "[…]"  # marks text left out between chosen chunks
TOKEN = re.compile(r"[a-z0-9]+")
STOPWORDS = frozenset(
    re.findall(
        r"\w+",
        "a an and are as at be by for from has have in is it its of on or that the this to "
        "was were will with which who what when where how our we you your their they",
    )
)
TITLES = {
    "ceo": "chief executive officer",
    "cfo": "chief financial officer",
    "cto": "chief technology officer",
    "coo": "chief operating officer",
    "cmo": "chief marketing officer",
    "cro": "chief revenue officer",
    "cio": "chief information officer",
    "ciso": "chief information security officer",
    "cpo": "chief product officer",
    "svp": "senior vice president",
    "evp": "executive vice president",
    "vp": "vice president",
}
# BM25's usual settings: how fast repeats stop adding, and how much length counts.
K1 = 1.2
B = 0.75


def tokens(text: str) -> list[str]:
    """Lowercase words and numbers, without common words; "CFO" adds its full title,
    figures add their significant digits, and emails count whole."""
    found = []
    for word in TOKEN.findall(text.lower()):
        if word in STOPWORDS:
            continue
        found.append(word)
        if word in TITLES:
            found += TITLES[word].split()
    found += figures(text)
    found += ["@" + email.lower() for email in EMAIL_PATTERN.findall(text)]
    return found


def figures(text: str) -> list[str]:
    """Each figure's first 3 significant digits ("~128" for 1.28, 1,280 and 1,280,000),
    leaving out years, so 2025 and 2026 don't match."""
    found = []
    for match in FIGURE.finditer(text):
        figure = match.group()
        if YEAR.fullmatch(figure):
            continue
        digits = figure.replace(",", "").replace(".", "").lstrip("0")
        if len(digits) >= 3:
            found.append("~" + digits[:3])
    return found


def chunk_text(text: str) -> list[str]:
    """~CHUNK_CHARS chunks along line breaks; a heading starts a new chunk, and a line
    longer than a chunk is split at sentence ends."""
    chunks: list[str] = []
    current: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal current, size
        if current:
            chunks.append("\n".join(current))
        current, size = [], 0

    for line in (piece for raw in text.splitlines() for piece in pieces(raw)):
        if line.startswith("#") and size >= MIN_CHUNK_CHARS:
            flush()
        if (
            size + len(line) > CHUNK_CHARS
            and size >= MIN_CHUNK_CHARS
            and not is_heading_only(current)
        ):
            flush()
        current.append(line)
        size += len(line) + 1
    flush()
    return chunks


def is_heading_only(lines: list[str]) -> bool:
    """A chunk that so far holds only a heading keeps its next line ("## Sara Varni" and
    "Chief Marketing Officer" belong together)."""
    return bool(lines) and all(line.startswith("#") for line in lines)


def pieces(line: str) -> list[str]:
    """A line, or a too-long line cut at sentence ends into chunk-sized pieces."""
    if len(line) <= CHUNK_CHARS:
        return [line] if line.strip() else []
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", line):
        while len(sentence) > CHUNK_CHARS:  # no sentence end for a long stretch
            if current:
                parts.append(current)
                current = ""
            parts.append(sentence[:CHUNK_CHARS])
            sentence = sentence[CHUNK_CHARS:]
        if current and len(current) + len(sentence) + 1 > CHUNK_CHARS:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def bm25(query: str, texts: list[str]) -> list[float]:
    """How well each text matches the query; 0 when they share no words."""
    query_words = set(tokens(query))
    counted = [Counter(tokens(text)) for text in texts]
    if not query_words or not counted:
        return [0.0] * len(texts)
    average = sum(sum(c.values()) for c in counted) / len(counted) or 1
    holding = Counter(word for c in counted for word in query_words if word in c)
    scores = []
    for c in counted:
        length = sum(c.values())
        score = 0.0
        for word in query_words & c.keys():
            rarity = math.log(1 + (len(counted) - holding[word] + 0.5) / (holding[word] + 0.5))
            repeats = c[word] * (K1 + 1) / (c[word] + K1 * (1 - B + B * length / average))
            score += rarity * repeats
        scores.append(score)
    return scores


def rank(query: str, chunks: list[str]) -> list[int]:
    """Chunk positions from best to worst match, leaving out chunks with no shared word."""
    scored = bm25(query, chunks)
    return sorted((i for i, s in enumerate(scored) if s > 0), key=lambda i: -scored[i])


def focus(text: str, questions: str | list[str]) -> str:
    """What a reader sees of a page: all of it if short; otherwise the chunks that start
    in its first MAX_SOURCE_CHARS, then the best chunk for each question in turn from the
    rest, within extra_chars(), in page order, with “[…]” where text was left out."""
    budget = extra_chars(text)
    if len(text) <= MAX_SOURCE_CHARS + budget:
        return text
    chunks = chunk_text(text)
    chosen: set[int] = set()
    start = 0
    for i, chunk in enumerate(chunks):
        if start >= MAX_SOURCE_CHARS:
            break
        chosen.add(i)
        start += len(chunk) + 1
    for i in in_turn(
        [rank(q, chunks) for q in ([questions] if isinstance(questions, str) else questions)]
    ):
        cost = len(chunks[i]) + len(GAP) + 2
        if i not in chosen and cost <= budget:
            chosen.add(i)
            budget -= cost
    parts, previous = [], -1
    for i in sorted(chosen):
        if parts and i != previous + 1:
            parts.append(GAP)
        parts.append(chunks[i])
        previous = i
    return "\n".join(parts)


def extra_chars(text: str) -> int:
    """How much past the opening a reader sees: RETRIEVED_CHARS, plus 5% of what a long
    page has beyond its opening, up to MAX_RETRIEVED_CHARS."""
    beyond = max(0, len(text) - MAX_SOURCE_CHARS)
    return min(MAX_RETRIEVED_CHARS, RETRIEVED_CHARS + beyond // 20)


def in_turn(rankings: list[list[int]]) -> list[int]:
    """Each ranking's best, then each one's second best, and so on, without repeats."""
    order: list[int] = []
    for depth in range(max((len(r) for r in rankings), default=0)):
        for ranking in rankings:
            if depth < len(ranking) and ranking[depth] not in order:
                order.append(ranking[depth])
    return order
