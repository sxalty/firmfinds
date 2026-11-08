"""The fact-checker: is each claim actually said by the source it cites?

The code checks (checks.py) already stop invented numbers and claims without a
source. This catches the subtler hallucination: a real source cited for something it
doesn't say. For each claim, code picks the best-matching passages from its cited
sources; one model call judges every claim from those passages only.

    supported      keep
    partly         keep, marked "⚠ Partly confirmed" after its citations
    not_supported  remove, and say why under Reliability notes
    contradicted   remove, and say what the source says instead

A claim marked for removal gets a second look in a second call. Given the same input the
checker flipped keep-or-remove on about 2% of real claims (2026-11-05), so a true claim could
go by chance. It goes only if the second look agrees; otherwise it stays, labeled "⚠ Not
fully confirmed", since the checker doubted it once (2026-11-07).
"""

import re

from firmfinds.core.models import Brief, Bullet, ClaimCheck, Source
from firmfinds.research.evidence import passages
from firmfinds.research.render import parse_date

# Factual sections whose claims are checked. Growth potential is labeled analysis, and
# its claims rest on the facts checked here.
CHECKED_SECTIONS = ("tldr", "financials", "developments", "deals", "people")
REMOVE = ("not_supported", "contradicted")
CLAIM_PASSAGES = 3
# TL;DR bullets summarize several facts ("offers IT, e-government, and digital health
# solutions"), so the checker needs more of the source to find every part; with 3
# passages, true summaries were removed as unsupported (Viettel Solution, SportsEngine).
SUMMARY_PASSAGES = 5
# However a page writes it: "</PASSAGE>", "</passage >", or never closing it.
PASSAGE_TAG = re.compile(r"<\s{0,3}/?\s{0,3}passage\b[^<>]*>?", re.IGNORECASE)


def claims_to_check(brief: Brief) -> list[tuple[str, Bullet]]:
    """(section, bullet) for every cited claim, in brief order; ids are list positions."""
    return [
        (section, bullet)
        for section in CHECKED_SECTIONS
        for bullet in getattr(brief, section)
        if bullet.source_ids and bullet.tag != "unavailable"
    ]


def evidence_text(claims: list[tuple[str, Bullet]], sources: dict[int, Source]) -> str:
    """Each claim with the passages from its cited sources, for the checker to read."""
    blocks = []
    for claim_id, (section, bullet) in enumerate(claims):
        lines = [f"Claim {claim_id}: {bullet.text}"]
        for source_id in bullet.source_ids:
            source = sources.get(source_id)
            if not source:
                continue
            count = SUMMARY_PASSAGES if section == "tldr" else CLAIM_PASSAGES
            found = passages(bullet.text, source.content, count) or [source.content[:300]]
            title = clean_passage(" ".join(source.title.split()))
            lines.append(f"  From source ({title}{published_on(source)}):")
            lines += [f"    <passage>{clean_passage(passage)}</passage>" for passage in found]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def clean_passage(passage: str) -> str:
    """A page can't end its quoted passage early and write outside it."""
    return PASSAGE_TAG.sub("", passage)


def published_on(source: Source) -> str:
    """ ", published 11 March 2026" when the search gave the page's date. The analysts see
    it and date news by it, so the checker must too: without it, 5 of 31 removals in the
    latest briefs were true developments whose article never wrote its own date
    (debug round, 2026-11-01)."""
    published = parse_date(source.published_date)
    return f", published {published.day} {published:%B %Y}" if published else ""


def marked_for_removal(checks: list[ClaimCheck]) -> list[int]:
    """The claim ids the checker would remove, in order."""
    return sorted({check.claim_id for check in checks if check.verdict in REMOVE})


def after_second_look(
    checks: list[ClaimCheck], rechecked: list[int], second: list[ClaimCheck]
) -> list[ClaimCheck]:
    """The first look's verdicts, with each removal the second look doesn't repeat turned
    into "partly". `second` numbers claims by their place in `rechecked`. A claim the
    second look gives no verdict on keeps the first one: nothing says it was wrong."""
    second_verdicts = {
        rechecked[check.claim_id]: check for check in second if 0 <= check.claim_id < len(rechecked)
    }
    merged = []
    for check in checks:
        again = second_verdicts.get(check.claim_id)
        if check.verdict in REMOVE and again is not None and again.verdict not in REMOVE:
            check = check.model_copy(
                update={
                    "verdict": "partly",
                    "reason": f"Doubted on one of two checks: {check.reason}",
                }
            )
        merged.append(check)
    return merged


def unchecked_count(claims: list[tuple[str, Bullet]], checks: list[ClaimCheck]) -> int:
    """How many claims got no verdict."""
    answered = {check.claim_id for check in checks}
    return sum(claim_id not in answered for claim_id in range(len(claims)))


def apply_checks(
    brief: Brief, claims: list[tuple[str, Bullet]], checks: list[ClaimCheck]
) -> tuple[Brief, list[str]]:
    """Remove unsupported and contradicted claims, label partly supported ones and ones
    the checker skipped, and return the cleaned brief with a note for each removal. A skipped
    claim stays, since nothing says it's wrong, but it hasn't been checked and mustn't look
    as if it had."""
    verdicts = {check.claim_id: check for check in checks}
    to_remove: set[int] = set()
    removed: list[str] = []
    for claim_id, (section, bullet) in enumerate(claims):
        check = verdicts.get(claim_id)
        if check is None:
            bullet.tag = "unconfirmed"
        elif check.verdict in REMOVE:
            to_remove.add(id(bullet))
            removed.append(f"{section}: “{bullet.text}”: {check.reason}")
        elif check.verdict == "partly":
            bullet.tag = "unconfirmed"
    cleaned = brief.model_copy()
    for section in CHECKED_SECTIONS:
        kept = [b for b in getattr(brief, section) if id(b) not in to_remove]
        setattr(cleaned, section, kept)
    return cleaned, removed
