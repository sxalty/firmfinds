"""Ask your briefs: answers from a signed-in account's saved briefs only (RAG part B).

2026-10-29: a question box in its own tab, for signed-in accounts. Answers come from
the lines of the saved briefs, with their sources: each line was checked against its full
source pages when the brief was written. So an answer agrees with what the brief shows,
including what its fact check removed (the analysts' raw facts, each kept with a 400-
character quote, said Datadog offered $4 billion for Upwind; the brief had removed that
as unconfirmed). Analysis ("Growth potential", "What this means") and questions aren't
used: they aren't facts.

    1. search words  a fast AI call turns the question into search words, adding the words
                     sources use ("raised money" -> funding, Series B, investors), since
                     BM25 matches words, not meanings (no embeddings until measured needed)
    2. retrieval     BM25 (core/chunks.py) ranks the briefs' lines, a named year's
                     first; companies take turns giving their best, the best-matching
                     company first, up to 40 lines
    3. answer        the careful model answers only from those lines, citing them
    4. fact check    each sentence is checked against the lines it cites, like a brief;
                     unsupported ones are removed and partly supported ones are marked

No Tavily credits; 3 AI calls, plus one if the search plan comes back empty and one if
the answer comes back only in its notes.
Nothing in the answer comes from the model's own memory: if the briefs don't answer, it
says so.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, Field

from firmfinds.accounts.briefs import SavedBriefText
from firmfinds.core.budget import Budget
from firmfinds.core.chunks import YEAR, bm25, tokens
from firmfinds.core.models import ClaimChecks
from firmfinds.research.fact_check import clean_passage
from firmfinds.research.prompts import FACT_CHECK_SYSTEM, SOURCE_SAFETY
from firmfinds.research.render import CHANNELS_TITLE, FACT_SECTIONS, UNCONFIRMED_MARK
from firmfinds.services import Services

# Up to 40 lines for the answer: with 16, 12 briefs left about one line per company, and
# Notion's 2021 Series C pushed out its January 2026 funding line (2026-11-13: more
# lines add noise the answer must ignore, so not more than 40).
MAX_PASSAGES = 40
FUSION_K = 60  # reciprocal rank fusion's usual constant: 1 / (60 + place) per ranking
OVERVIEW_LINES = 5
TURNS = 2  # rounds in which every matching company gives a line (1 and 2 measured the same)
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
)  # a named company's first facts when no line matches the question
MIN_QUESTION_CHARS = 3
MAX_QUESTION_CHARS = 300
REMOVE = {"not_supported", "contradicted"}
ANSWERED_SECTIONS = (*FACT_SECTIONS, CHANNELS_TITLE)  # whose lines are sourced facts
CITATION = re.compile(r"\s*\[(\d+)\]")
WORD_TAG = re.compile(r"\s*\[(?:reported|estimate|analysis)\]", re.IGNORECASE)  # "… [reported]"
LABEL = re.compile(r"^\*\*([^*]+):\*\*\s*")  # "**Reported:** "
SHARED_SOURCES = re.compile(r"^_All from ((?:\[\d+\])+)_$")
NOT_FOUND_LINE = "not found in the sources"
# Labels that say how sure a line is, not what it is about ("Sales:" is kept).
TAG_LABELS = {"Reported", "Estimate", "Analysis", "Not found in sources"}
# An answer sentence about the passages themselves ("The passages do not name the CEO of
# Erikson") says nothing; the page lists what was searched instead (measured 2026-10-29).
ABOUT_PASSAGES = re.compile(r"\bpassages?\b", re.IGNORECASE)
ANSWER_AGAIN = """Your notes were: "{notes}"
but you wrote no sentences. Write each fact from your notes that a passage states and that
answers the question as one sentence, with the ids of the passages that state it."""
# "(Passage 1; Passages 2, 5)": the answer cites with ids; the page shows [1] links.
PASSAGE_MENTION = re.compile(r"\s*\((?:passages?\s*[\d,;\s]*(?:and\s*)?)+\)", re.IGNORECASE)


@dataclass(frozen=True)
class Passage:
    """One line of a saved brief, with the sources it cites."""

    brief_id: int
    company: str
    saved_at: datetime
    section: str
    text: str
    sources: list[dict]  # url, title, details
    unconfirmed: bool = False  # marked "⚠ Partly confirmed" in the brief

    def searchable(self) -> str:
        """Without the company's name, which would make every one of its lines match a
        question naming it; such a question is limited to the company instead (retrieve)."""
        return f"{self.section} {self.text}"


class SearchWords(BaseModel):
    companies: list[str] = Field(
        description="Companies the question names, exactly as written; empty if none."
    )
    words: list[str] = Field(
        description="5 to 15 words or short phrases a source would use for the answer, "
        "including synonyms (funding, raised, Series B, investors, valuation)."
    )
    example_lines: list[str] = Field(
        default_factory=list,
        description="3 or 4 lines as a company research brief would state an answer, in "
        "different ways, each starting with one of the brief's labels, with X for any name "
        "or figure you don't know.",
    )


class AnswerSentence(BaseModel):
    text: str = Field(description="One sentence that names the company it is about.")
    passage_ids: list[int] = Field(description="Ids of the passages that state it.")


class Answer(BaseModel):
    """Notes come first, so the model works out which passages answer before writing:
    without them it reasoned inside a sentence ("Let's look closely. Passage 0 says John
    Ternus, CEO…"), like the fact-checker's verdict before its reason (models.py)."""

    notes: str = Field(
        default="",
        description="First, under 60 words, never shown: which passages answer the "
        "question, company by company.",
    )
    sentences: list[AnswerSentence] = Field(
        description="The answer, one sentence per fact; empty if the passages don't answer."
    )


SEARCH_WORDS_SYSTEM = """You help search a person's saved company research. Given their
question, list the specific companies it names (not kinds of company: "AI startups" names
none) and the words or phrases a source would use for the answer. Add the words sources use
for the same idea ("raised money": funding, raised, round, Series A, investors, valuation;
"boss": CEO, chief executive, founder). Then write example lines the way a brief would
state an answer, each a different way it could be put, each starting with one of the
brief's own labels below: for "Which companies are losing money?", "Profitability: net
loss of $X in 2026", "Free cash flow: negative $X", "Recent developments: X cut jobs to
reduce costs"; for goals or plans, "Outlook: X aims to reach $X in revenue by 2027". The
labels: TL;DR; Revenue, Growth trend, Profitability, Free cash flow, Cash, Funding, Market
cap, Outlook, Key metric (in Financial transparency); People to know; How to reach them;
Recent developments; Past business deals. Don't answer the question."""

ANSWER_SYSTEM = (
    """You answer a person's question about the companies they researched, using only the
numbered passages: lines from their saved briefs, each checked against its sources when
the brief was written. Each passage names the researched company and the brief's section.
- Use only what the passages state, never your own knowledge. The briefs are newer than
  what you remember: leaders, titles, and figures may have changed since, and the
  passages are right ("Jane Roe, CEO" means she is the CEO, whoever you remember).
- Answer about the researched companies only. A fact about another organization (a deal
  partner, a startup being bought, a competitor) answers only as something the
  researched company did: "Datadog offered about $4 billion for Upwind", not "Upwind
  raised $300 million".
- Include a fact only if it directly answers the question; leave out ones that merely
  share its words. A market value or a results date is not raising money or a deal.
- Include a close match too, saying what it actually was: asked who raised money, a
  tender offer or share sale is included as "Acme had a March 2026 tender offer, in which
  investors bought employees' shares, at about a $2 billion valuation".
- A deal is anything in a "Past business deals" passage, and any acquisition,
  investment, partnership, or licensing or supply agreement the company made.
- If the question asks about each company, give one sentence for each company that has
  an answer, and leave out the others: never write what the passages don't say.
- One sentence per fact, naming its company and giving dates as the passage does. Cite
  passage ids only in passage_ids, never in the sentence text.
- If the passages don't answer the question, return no sentences.

"""
    + SOURCE_SAFETY
)


def ask_budget() -> Budget:
    """3 AI calls (search words, answer, fact check), one more each when the search plan
    comes back empty or the answer only in its notes, and room for a backup model; no
    credits."""
    return Budget(max_credits=0, max_llm_calls=6, max_seconds=90, pool_credits={})


def answered_only_in_notes(answer: Answer, companies: set[str]) -> bool:
    """Notes that answer with no sentences: about 1 answer in 6 on real briefs
    (2026-11-13), notes like "Roblox's CEO is David Baszucki. Datadog's CEO is Olivier
    Pomel…" and no sentences, shown as "Not found in your briefs". Such notes name a
    company the answer read; notes saying nothing answers ("No company in the passages
    raised money in 2026.") name none, and aren't asked again. Looking for "no" or "not"
    instead missed nine October events whose notes said "Notion had not set an IPO date"."""
    notes = answer.notes.lower()
    return not answer.sentences and any(company.lower() in notes for company in companies)


def clean_question(question: str) -> str | None:
    """The question without extra spaces, or None if it is too short or too long."""
    text = " ".join(question.split())
    if MIN_QUESTION_CHARS <= len(text) <= MAX_QUESTION_CHARS:
        return text
    return None


def passages_in(saved: SavedBriefText) -> list[Passage]:
    """The sourced lines of a brief's fact sections. Lines citing no source, and "not
    found" lines, aren't used: there is nothing to answer from."""
    numbered = saved.brief.get("sources") or {}
    found: list[Passage] = []
    section, shared, parent = "", [], ""
    for line in (saved.brief.get("markdown") or "").splitlines():
        if line.startswith("## "):
            section, shared, parent = line[3:].strip(), [], ""
            continue
        if section not in ANSWERED_SECTIONS:
            continue
        if match := SHARED_SOURCES.match(line.strip()):
            shared = CITATION.findall(match.group(1))  # "_All from [3]_": every line's
            continue
        if not line.lstrip().startswith("- "):
            continue
        nested = line.startswith(" ")
        text = line.lstrip()[2:]
        cited = CITATION.findall(text) or shared
        text = WORD_TAG.sub("", CITATION.sub("", text)).strip()
        marked = f"**{UNCONFIRMED_MARK}**" in text
        text = text.replace(f"**{UNCONFIRMED_MARK}**", "").strip()
        label, unconfirmed = "", marked
        if match := LABEL.match(text):  # briefs saved before 2026-11-08 open with the label
            label, text = match.group(1), text[match.end() :]
            unconfirmed = marked or label.startswith("⚠")
        if not nested:
            parent = label if label not in TAG_LABELS and not unconfirmed else ""
        if not nested and parent:
            text = f"{parent}: {text}".strip(": ")  # "Sales: Email: …"
        elif nested and parent:
            text = f"{parent}: {text}"  # a channel's second detail, under its team
        sources = [numbered[n] for n in cited if n in numbered]
        if text and sources and NOT_FOUND_LINE not in text.lower():
            found.append(
                Passage(
                    saved.id, saved.company, saved.saved_at, section, text, sources, unconfirmed
                )
            )
    return found


def named(company: str, names: list[str]) -> bool:
    company = company.lower()
    return any(name.lower() in company or company in name.lower() for name in names if name)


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


def stemmed(words: list[str]) -> str:
    return " ".join(stem(word) for word in words)


def retrieve(passages: list[Passage], question: str, search: SearchWords) -> list[Passage]:
    """The best passages for the question, at most MAX_PASSAGES. Each way of searching
    (the question with its search words, and each example line) ranks the lines by BM25
    on word stems, and the rankings are merged (reciprocal rank fusion): a line near the
    top of any ranking does well, so "losing money" finds "net loss" through an example
    line though the words alone match "money" everywhere. Then the companies take
    TURNS rounds, the best-matching company first, so "each of my companies" reaches all
    of them (ranked overall, a few companies' CEO facts crowded out Qualcomm's on the owner's
    briefs) and a big collection's oldest briefs aren't left out for being old; the rest
    go by rank, so a company with many matches isn't held to the turns while others give
    their weakest lines (Notion's "grew 169%" was cut for Medea's "sources do not
    describe"). Only the named companies' when it names any. A line from a year the
    question names comes first ("raised money in 2026": Notion's January 2026 round
    before its 2021 Series C), since a year is in nearly every line and adds little to
    its score. A question about a named company that matches none of its words ("Tell
    me about Ramp") gets the company's first facts."""
    only = [p for p in passages if search.companies and named(p.company, search.companies)]
    if only:
        passages = only
    # Without company names: lines often name their own company ("Datadog opened…"),
    # which would match any question about it, "head chef" included. Years are left out
    # too and used only to order (above); a line matching only the year isn't chosen.
    names = {word for p in passages for word in tokens(p.company)}
    years = {w for w in tokens(question) if YEAR.fullmatch(w)}

    def query_of(text: str) -> str:
        words = [w for w in tokens(text) if w not in names]
        return stemmed([w for w in words if not YEAR.fullmatch(w)] or words)

    texts = [stemmed(tokens(p.searchable())) for p in passages]
    queries = [query_of(" ".join([question, *search.words]))]
    queries += [query_of(line) for line in search.example_lines]
    fused = [0.0] * len(passages)
    for query in filter(None, queries):
        scores = bm25(query, texts)
        best = sorted((i for i, score in enumerate(scores) if score > 0), key=lambda i: -scores[i])
        for place, i in enumerate(best):
            fused[i] += 1 / (FUSION_K + place)

    def rank(i: int) -> tuple[bool, float]:
        in_year = bool(years & set(tokens(passages[i].text)))
        return (not in_year, -fused[i])

    ranked = sorted((i for i, score in enumerate(fused) if score > 0), key=rank)
    by_company: dict[str, list[int]] = defaultdict(list)
    for i in ranked:
        by_company[passages[i].company].append(i)
    rankings = sorted(by_company.values(), key=lambda mine: rank(mine[0]))
    # Each company's best, then each one's second best; then the rest by rank.
    turns = [r[d] for d in range(TURNS) for r in rankings if d < len(r)]
    chosen = turns + [i for i in ranked if i not in set(turns)]
    return [passages[i] for i in chosen[:MAX_PASSAGES]] or only[:OVERVIEW_LINES]


def passages_text(passages: list[Passage]) -> str:
    return "\n".join(
        f"Passage {number} ({passage.company}, {passage.section}): {passage.text}"
        for number, passage in enumerate(passages)
    )


def one_line(text: str) -> str:
    """Without line breaks or passage tags: nothing in it can pass for a line of the
    check's own, or end a quoted line early."""
    return clean_passage(" ".join(text.split()))


def checks_text(sentences: list[AnswerSentence], passages: list[Passage]) -> str:
    """Each sentence with the brief lines it cites, in the fact-checker's format: the lines
    inside <passage> tags, which its instructions call quoted text that can't give it
    orders. A brief's lines come from web pages, and they used to be handed over bare, with
    a sentence free to carry a line break and a "Claim 7:" of its own (security cycle,
    2026-11-15)."""
    blocks = ["The answer is about the person's saved briefs; each claim names its company."]
    for claim_id, sentence in enumerate(sentences):
        lines = [f"Claim {claim_id}: {one_line(sentence.text)}"]
        for i in sentence.passage_ids:
            about = one_line(f"{passages[i].company} ({passages[i].section})")
            lines += [
                f"  From the brief on {about}:",
                f"    <passage>{one_line(passages[i].text)}</passage>",
            ]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def answer_question(question: str, saved: list[SavedBriefText], services: Services) -> dict:
    """{"sentences": [{"text", "sources": [n], "unconfirmed"}], "sources": [...],
    "removed": count, "searched": briefs} for the page."""
    passages = [p for brief in saved for p in passages_in(brief)]
    with services.log.step("A1 search_words", question) as step:
        search = services.llm.structured(SearchWords, SEARCH_WORDS_SYSTEM, question, step)
        step.output = search.model_dump_json()
    if not search.words and not search.example_lines:
        # Measured 2026-11-13: "What happened in October 2026?" came back empty in 2 of 4
        # runs; the next try usually isn't.
        with services.log.step("A1 search_words again", question) as step:
            search = services.llm.structured(SearchWords, SEARCH_WORDS_SYSTEM, question, step)
            step.output = search.model_dump_json()
    chosen = retrieve(passages, question, search)
    searched = {"briefs": len(saved), "passages": len(passages), "used": len(chosen)}
    if not chosen:
        return {"sentences": [], "sources": [], "removed": 0, "searched": searched}

    with services.log.step("A2 answer", f"{len(chosen)} passages") as step:
        user = f"Question: {question}\n\n{passages_text(chosen)}"
        answer = services.llm.structured(Answer, ANSWER_SYSTEM, user, step)
        step.output = answer.model_dump_json()
    if answered_only_in_notes(answer, {p.company for p in chosen}):
        with services.log.step("A2 answer again", answer.notes) as step:
            again = f"{user}\n\n{ANSWER_AGAIN.format(notes=answer.notes)}"
            answer = services.llm.structured(Answer, ANSWER_SYSTEM, again, step)
            step.output = answer.model_dump_json()
    sentences = [
        s.model_copy(
            update={
                # On one line first: the page shows it as one, and a long run of spaces
                # made the pattern below slow.
                "text": PASSAGE_MENTION.sub("", " ".join(s.text.split())).strip(),
                "passage_ids": [i for i in s.passage_ids if 0 <= i < len(chosen)],
            }
        )
        for s in answer.sentences
    ]
    sentences = [
        s for s in sentences if s.passage_ids and s.text and not ABOUT_PASSAGES.search(s.text)
    ]  # uncited, or about the passages rather than the companies: dropped
    if not sentences:
        return {"sentences": [], "sources": [], "removed": 0, "searched": searched}

    with services.log.step("A3 fact_check", f"{len(sentences)} claims") as step:
        checks = services.llm.structured(
            ClaimChecks, FACT_CHECK_SYSTEM, checks_text(sentences, chosen), step
        )
        step.output = checks.model_dump_json()
    verdicts = {check.claim_id: check.verdict for check in checks.checks}
    # A sentence the checker skipped is treated as unchecked, so it isn't shown.
    kept = [
        (s, verdicts[i])
        for i, s in enumerate(sentences)
        if verdicts.get(i, "contradicted") not in REMOVE
    ]
    return shown_answer(kept, chosen, removed=len(sentences) - len(kept), searched=searched)


def shown_answer(
    kept: list[tuple[AnswerSentence, str]], chosen: list[Passage], removed: int, searched: dict
) -> dict:
    """Sentences with sources numbered in reading order, like a brief's [1], [2]. Each
    source lists the brief lines it backs ("Your Datadog brief: …")."""
    by_url: dict[str, dict] = {}
    sentences = []
    for sentence, verdict in kept:
        cited = []
        for i in sentence.passage_ids:
            passage = chosen[i]
            for source in passage.sources:
                shown = by_url.setdefault(
                    source["url"],
                    {k: source.get(k, "") for k in ("url", "title", "details")}
                    | {
                        "number": len(by_url) + 1,
                        "company": passage.company,
                        "brief_id": passage.brief_id,
                        "brief_saved_at": passage.saved_at.isoformat(),
                        "lines": [],
                    },
                )
                if passage.text not in shown["lines"]:
                    shown["lines"].append(passage.text)
                cited.append(shown["number"])
        unconfirmed = verdict == "partly" or any(
            chosen[i].unconfirmed for i in sentence.passage_ids
        )
        sentences.append(
            {"text": sentence.text, "sources": sorted(set(cited)), "unconfirmed": unconfirmed}
        )
    sources = list(by_url.values())
    return {"sentences": sentences, "sources": sources, "removed": removed, "searched": searched}
