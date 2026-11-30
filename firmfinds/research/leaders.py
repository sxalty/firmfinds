"""When sources name different CEOs: who is current, and what about the others.

Pages disagree because leaders change and because of who a page quotes: Grammarly's old
press page named its former CEO beside the current one (2026-11-01), and a customer's
quote on Notion's homepage, "Michael Truell, Co-founder & CEO", read as Notion's CEO
(2026-11-05). An instruction to the analysts helps but isn't reliable: with it, 8 of 12
runs still claimed him. So code decides, from what the sources show. Who is current:

    1. An acting or interim CEO: they are there because the last one left.
    2. Otherwise whoever Wikipedia names as CEO.
    3. Otherwise whoever has clearly the most sources. A page on the company's own site that
       names them its CEO ("Acme's CEO Jane Roe") counts twice, so a real CEO cited only
       there isn't outvoted by news about someone else (2026-11-07). Not more than that:
       an old press release on the site may name a former CEO.

With none of these, nothing changes: the code doesn't guess. The others are marked "may
be outdated" (2026-11-05: a mark rather than removal, as the code can't be sure), or
left out if they appear only on the company's own site with no company named, as a quote's
signature does; a warning about such a person goes too.
"""

import re
from dataclasses import dataclass

from firmfinds.core.models import Brief, Source
from firmfinds.discovery.websites import normalized

OUTDATED = "may be outdated"  # read back by prep/pack.py and web/sheet_html.py
MAY_BE_OUTDATED = f" ({OUTDATED})"
CEO_TITLE = re.compile(r"\b(?:ceo|chief executive(?: officer)?)\b", re.IGNORECASE)
# Not the head of the company now: "Deputy CEO", "Co-CEO", "CEO Brazil" (Nubank).
NOT_THE_HEAD = re.compile(
    r"\b(?:former|ex|past|previous|deputy|vice|assistant|regional|division|country|co)[\s-]+$",
    re.IGNORECASE,
)
NEWEST = re.compile(r"\b(?:acting|interim)\b", re.IGNORECASE)
# Staff around the CEO, not the CEO: "Chief of Staff & Chief Executive Officer, Office of".
STAFF = re.compile(r"\bchief of staff\b|\boffice of\b", re.IGNORECASE)
# Which company, anywhere after the title: "CEO of VNG", "CEO and Co-founder of Venue",
# "Chief Executive Officer, Starbucks China" (a part of the company has its own CEO).
NAMED_COMPANY = re.compile(r"(?:\b(?:of|at)\s+(?:the\s+)?|^\s*,\s*)(.+)$", re.IGNORECASE)
# What may follow the title and still mean this company's CEO: "CEO and CFO", "CEO & Founder".
SAME_COMPANY = re.compile(r"^\s*(?:$|and\b|&|/)")
PAST_WORDS = re.compile(r"\b(?:former|ex|previous|until|stepped|left|departed)\b", re.IGNORECASE)
# "Michael Truell" in a warning: two or three capitalized words.
PERSON_NAME = re.compile(r"\b[A-Z][\w’'-]+(?: [A-Z][\w’'-]+){1,2}\b")
NEAR = 100
MANY_MORE = 2  # "clearly the most": at least twice anyone else's sources, and at least 2


@dataclass
class CeoTitle:
    """One person's CEO title in the People section."""

    bullet: int
    title: int
    name: str
    source_ids: list[int]
    newest: bool


def company_led(title: str, company: str) -> str | None:
    """Which company a title says its holder heads, normalized, or None if it isn't such a
    title. "Co-founder & CEO" -> the company; "CEO of VNG" -> "vng"; "CEO Brazil" -> None."""
    match = CEO_TITLE.search(title)
    if not match or NOT_THE_HEAD.search(title[: match.start()]) or STAFF.search(title):
        return None
    rest = title[match.end() :].rstrip(" .")
    if named := NAMED_COMPANY.search(rest):
        return normalized(named.group(1).strip(" ."))
    return normalized(company) if SAME_COMPANY.match(rest) else None


def people_titles(brief: Brief, company: str) -> dict[str, list[CeoTitle]]:
    """Each company's CEO titles in the brief."""
    led: dict[str, list[CeoTitle]] = {}
    for b, bullet in enumerate(brief.people):
        name, _, titles = (part.strip() for part in bullet.text.partition(","))
        if not name.split():
            continue  # no person to weigh (checks.py leaves such lines out before this)
        for t, title in enumerate(titles.split("; ")):
            if MAY_BE_OUTDATED.strip() in title:
                continue
            if (head_of := company_led(title, company)) is not None:
                entry = CeoTitle(b, t, name, bullet.source_ids, bool(NEWEST.search(title)))
                led.setdefault(head_of, []).append(entry)
    return led


def wikipedia_names_as_ceo(name: str, sources: list[Source]) -> bool:
    surname = name.split()[-1]
    for source in sources:
        if "wikipedia.org" not in source.url:
            continue
        for match in re.finditer(re.escape(surname), source.content):
            near = source.content[max(0, match.start() - NEAR) : match.end() + NEAR]
            if CEO_TITLE.search(near) and not PAST_WORDS.search(near):
                return True
    return False


OWN_SITE_WEIGHT = 2


def source_weight(name: str, company: str, source: Source) -> int:
    """How much a source counts for a person being CEO: twice for the company's own page
    naming them its CEO, once otherwise."""
    if source.official and names_company_as_ceo(name, company, source, current_only=True):
        return OWN_SITE_WEIGHT
    return 1


def current_ceo(
    titles: list[CeoTitle], sources: list[Source], company: str
) -> tuple[str | None, bool]:
    """(who is current, or None if the sources don't show it; whether a change is known)."""
    names = {title.name for title in titles}
    newest = {title.name for title in titles if title.newest}
    if len(newest) == 1:
        return newest.pop(), True
    named = {name for name in names if wikipedia_names_as_ceo(name, sources)}
    if len(named) == 1:
        return named.pop(), False
    by_id = {source.id: source for source in sources}
    counts: dict[str, int] = {}
    for title in titles:
        weights = {
            i: source_weight(title.name, company, by_id[i]) for i in title.source_ids if i in by_id
        }
        counts[title.name] = max(counts.get(title.name, 0), sum(weights.values()))
    top = max(counts, key=lambda name: counts[name])
    others = [count for name, count in counts.items() if name != top]
    if counts[top] >= MANY_MORE and all(counts[top] >= MANY_MORE * count for count in others):
        return top, False
    return None, False


def only_a_signature(name: str, company: str, source_ids: list[int], sources: list[Source]) -> bool:
    """Whether a person's CEO title comes only from the company's own pages, with no sign of
    which company they lead, as under a customer's quote. "said Jane Roe, CEO of Acme" and
    "Acme's CEO Jane Roe" name it; "Jane RoeCo-founder & CEO" doesn't."""
    cited = [source for source in sources if source.id in source_ids]
    if not cited or not all(source.official for source in cited) or not company_words(company):
        return False
    return not any(names_company_as_ceo(name, company, source) for source in cited)


def company_words(company: str) -> list[str]:
    return [re.escape(word) for word in normalized(company).split() if len(word) >= 3]


def names_company_as_ceo(
    name: str, company: str, source: Source, current_only: bool = False
) -> bool:
    """Whether a page names this person the company's CEO near their surname: "said Jane
    Roe, CEO of Acme" or "Acme's CEO Jane Roe"; with `current_only`, not "former CEO"."""
    words = company_words(company)
    if not words:
        return False
    company_name = "|".join(words)
    says_company = re.compile(
        rf"\b(?:{company_name})\b(?:['’]s)?\s+(?:\w+\s+)?(?:ceo|chief executive)"
        rf"|(?:ceo|chief executive(?: officer)?)\s*(?:of|at|,|-|–)\s*(?:the\s+)?"
        rf"(?:{company_name})\b",
        re.IGNORECASE,
    )
    for match in re.finditer(re.escape(name.split()[-1]), source.content):
        near = source.content[max(0, match.start() - NEAR) : match.end() + NEAR]
        found = says_company.search(near)
        if found and not (
            current_only and PAST_WORDS.search(near[max(0, found.start() - 20) : found.end()])
        ):
            return True
    return False


def warning_about_signature(
    warning: str, kept: set[str], company: str, sources: list[Source]
) -> bool:
    """Whether a warning's CEO conflict is over someone only ever signed on the company's
    own site, and not in People: the false alarm about a customer."""
    if not CEO_TITLE.search(warning) or not kept:
        return False
    official = [source.id for source in sources if source.official]
    for name in PERSON_NAME.findall(warning):
        if normalized(name) in kept or name.split()[-1] not in " ".join(
            source.content for source in sources if source.official
        ):
            continue
        beside_title = re.compile(
            rf"{re.escape(name)}[\s,–-]{{0,3}}(?:co-?founder\s*(?:&|and)\s*)?"
            rf"(?:ceo|chief executive)",
            re.IGNORECASE,
        )
        signed = any(beside_title.search(s.content) for s in sources if s.official)
        elsewhere = [s.id for s in sources if name in s.content and s.id not in official]
        if signed and not elsewhere and only_a_signature(name, company, official, sources):
            return True
    return False


def review_ceos(brief: Brief, company: str, sources: list[Source]) -> Brief:
    """A copy of the brief with each company's former CEOs marked or left out."""
    reviewed = brief.model_copy(deep=True)
    marks: set[tuple[int, int]] = set()
    drops: set[tuple[int, int]] = set()
    for titles in people_titles(brief, company).values():
        if len({title.name for title in titles}) < 2:
            continue
        current, change_known = current_ceo(titles, sources, company)
        if current is None:
            continue
        for title in titles:
            if title.name == current:
                continue
            signature = only_a_signature(title.name, company, title.source_ids, sources)
            (drops if signature and not change_known else marks).add((title.bullet, title.title))

    people = []
    for b, bullet in enumerate(reviewed.people):
        name, _, titles = (part.strip() for part in bullet.text.partition(","))
        kept = [
            f"{title.rstrip(' .')}{MAY_BE_OUTDATED}" if (b, t) in marks else title
            for t, title in enumerate(titles.split("; "))
            if (b, t) not in drops
        ]
        if kept:
            if marks or drops:
                bullet.text = f"{name}, {'; '.join(kept)}"
            people.append(bullet)
    reviewed.people = people

    kept_names = {normalized(b.text.partition(",")[0]) for b in people}
    reviewed.caveats = [
        caveat
        for caveat in reviewed.caveats
        if not warning_about_signature(caveat, kept_names, company, sources)
    ]
    return reviewed
