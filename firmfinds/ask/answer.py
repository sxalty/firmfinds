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
    2. retrieval     BM25 (core/chunks.py) ranks each brief's lines; companies
                     take turns giving their best, so "each of my companies" reaches all
                     of them (ranked overall, a few companies' CEO facts crowded out
                     Qualcomm's on real briefs)
    3. answer        the careful model answers only from those lines, citing them
    4. fact check    each sentence is checked against the lines it cites, like a brief;
                     unsupported ones are removed and partly supported ones are marked

No Tavily credits; 3 AI calls. Nothing in the answer comes from the model's own memory:
if the briefs don't answer, it says so.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, Field

from firmfinds.accounts.briefs import SavedBriefText
from firmfinds.core.budget import Budget
from firmfinds.core.chunks import bm25, tokens
from firmfinds.core.models import ClaimChecks
from firmfinds.research.prompts import FACT_CHECK_SYSTEM, SOURCE_SAFETY
from firmfinds.research.render import CHANNELS_TITLE, FACT_SECTIONS, UNCONFIRMED_MARK
from firmfinds.services import Services

MAX_PASSAGES = 16
PER_COMPANY = 5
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
question, list the companies it names and the words or phrases a source would use for the
answer. Add the words sources use for the same idea ("raised money": funding, raised,
round, Series A, investors, valuation; "boss": CEO, chief executive, founder). Don't answer
the question."""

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
    """3 AI calls (search words, answer, fact check), with room for one retry; no credits."""
    return Budget(max_credits=0, max_llm_calls=4, max_seconds=90, pool_credits={})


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


def retrieve(passages: list[Passage], question: str, search: SearchWords) -> list[Passage]:
    """The best passages for the question: BM25 on the question and its search words
    within each company's brief, the companies taking turns, at most PER_COMPANY each;
    only the named companies' when it names any. A question about a named company that
    matches none of its words ("Tell me about Ramp") gets the company's first facts."""
    only = [p for p in passages if search.companies and named(p.company, search.companies)]
    if only:
        passages = only
    # Without company names: lines often name their own company ("Datadog opened…"),
    # which would match any question about it, "head chef" included.
    names = {word for p in passages for word in tokens(p.company)}
    query = " ".join(w for w in tokens(" ".join([question, *search.words])) if w not in names)
    by_company: dict[str, list[Passage]] = defaultdict(list)
    for passage in passages:
        by_company[passage.company].append(passage)
    rankings: list[list[Passage]] = []
    for mine in by_company.values():
        scores = bm25(query, [p.searchable() for p in mine])
        best = sorted((i for i, score in enumerate(scores) if score > 0), key=lambda i: -scores[i])
        rankings.append([mine[i] for i in best[:PER_COMPANY]])
    # Each company's best, then each one's second best, and so on.
    chosen = [r[depth] for depth in range(PER_COMPANY) for r in rankings if depth < len(r)]
    return chosen[:MAX_PASSAGES] or only[:PER_COMPANY]


def passages_text(passages: list[Passage]) -> str:
    return "\n".join(
        f"Passage {number} ({passage.company}, {passage.section}): {passage.text}"
        for number, passage in enumerate(passages)
    )


def checks_text(sentences: list[AnswerSentence], passages: list[Passage]) -> str:
    """Each sentence with the quotes it cites, in the fact-checker's format."""
    blocks = ["The answer is about the person's saved briefs; each claim names its company."]
    for claim_id, sentence in enumerate(sentences):
        lines = [f"Claim {claim_id}: {sentence.text}"]
        for i in sentence.passage_ids:
            lines += [
                f"  From the brief on {passages[i].company} ({passages[i].section}):",
                f"    - {passages[i].text}",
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
    chosen = retrieve(passages, question, search)
    searched = {"briefs": len(saved), "passages": len(passages), "used": len(chosen)}
    if not chosen:
        return {"sentences": [], "sources": [], "removed": 0, "searched": searched}

    with services.log.step("A2 answer", f"{len(chosen)} passages") as step:
        user = f"Question: {question}\n\n{passages_text(chosen)}"
        answer = services.llm.structured(Answer, ANSWER_SYSTEM, user, step)
        step.output = answer.model_dump_json()
    sentences = [
        s.model_copy(
            update={
                "text": PASSAGE_MENTION.sub("", s.text).strip(),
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
