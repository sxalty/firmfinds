"""Turns a checked brief into Markdown with a numbered source list."""

import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

from firmfinds.core.models import (
    CONTACT_CHANNELS,
    REVIEW_CRITERIA,
    Brief,
    Bullet,
    CompanyChannel,
    ExpertReview,
    PersonContact,
    Source,
)

SECTION_TITLES = {
    "tldr": "TL;DR",
    "financials": "Financial transparency",
    "developments": "Recent developments",
    "deals": "Past business deals",
    "growth": "Growth potential (analysis, not established fact)",
    "people": "People to know",
}
# The sections whose bullets are sourced facts: all but the analysis.
FACT_SECTIONS = tuple(title for key, title in SECTION_TITLES.items() if key != "growth")
CHANNELS_TITLE = "How to reach them"


def section_bullets(markdown: str) -> dict[str, list[str]]:
    """Each "## " section's top-level bullets, without their "- "."""
    found: dict[str, list[str]] = {}
    bullets = None
    for line in markdown.splitlines():
        if line.startswith("## "):
            bullets = found.setdefault(line[3:].strip(), [])
        elif bullets is not None and line.startswith("- "):
            bullets.append(line[2:])
    return found


TAG_LABELS = {
    "reported": "Reported",
    "estimate": "Estimate",
    "unavailable": "Not found in sources",
    "conflicting": "⚠ Sources conflict",
    "outdated": "⚠ May be outdated",
    "analysis": "Analysis",
}
# After a line's citations, not before it: a bold label opening a line that is nearly all
# confirmed read as an alarm (2026-11-08; three of Datadog's five TL;DR lines).
UNCONFIRMED_MARK = "⚠ Partly confirmed"

STALE_AFTER = timedelta(days=365)
# Always shown, found or not, so readers see what is missing instead of guessing (on
# 2026-10-28; Ramp's brief had no profitability line at all). Funding and valuation only
# for companies without a market cap: a public company's private rounds are old news.
CORE_FIGURES = ("Revenue", "Profitability")
PRIVATE_FIGURES = ("Funding", "Valuation")
# How a public company reports, unless the figures also give a funding round. "Fiscal year"
# isn't enough: a nonprofit and private companies say it too (replay, 2026-11-08).
PUBLIC_REPORTING = re.compile(r"(?<!\bno )\bGAAP\b")  # Notion: "no GAAP figures"
CHANNEL_TITLES = {
    "partnerships": "Partnerships",
    "sales": "Sales",
    "general": "Main contact",
}
MAX_DETAILS_PER_CHANNEL = 2
NO_CHANNELS = "No published email or phone number found in the sources checked."


def one_line(text: str) -> str:
    """Text from a web page or the AI, on one line. The brief's Markdown is read line by
    line (sections, bullets, sources), so a line break inside a title or a bullet added
    lines of its own: ones the brief never showed and the fact check never saw, which Ask
    your briefs then read as checked lines (security cycle, 2026-11-15)."""
    return " ".join(text.split())


def source_title(title: str) -> str:
    """A page's title for the source list, which reads "[n] Title — https://address". A
    title holding " — https://…" of its own gave its citation that address instead of the
    page's: a page could show as sec.gov (security cycle, 2026-11-15)."""
    return re.sub(r" — (?=https?://)", " - ", one_line(title), flags=re.IGNORECASE)


def parse_date(text: str | None) -> datetime | None:
    """Parse the date formats Tavily returns (RFC 2822 or ISO 8601)."""
    if not text:
        return None
    for parse in (parsedate_to_datetime, datetime.fromisoformat):
        try:
            parsed = parse(text)
        except (TypeError, ValueError):
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def is_stale(source: Source, now: datetime) -> bool:
    published = parse_date(source.published_date)
    return published is not None and now - published > STALE_AFTER


class Citer:
    """Numbers sources in the order the reader first meets them: [1], [2], [3]…

    Sources get internal ids as they are collected (Datadog's run collected 21 pages and
    cited 14), so printing those ids made citations look random. A brief is
    rendered top to bottom with one Citer, and its Sources list follows the same order."""

    def __init__(self) -> None:
        self.numbers: dict[int, int] = {}  # internal source id -> display number

    def number(self, source_id: int) -> int:
        return self.numbers.setdefault(source_id, len(self.numbers) + 1)

    def __call__(self, source_ids: list[int]) -> str:
        shown = sorted({self.number(i) for i in source_ids})
        return "".join(f"[{n}]" for n in shown)


def render_bullet(bullet: Bullet, cite: Citer) -> str:
    text = one_line(bullet.text)
    if bullet.tag == "unconfirmed":
        citations = cite(bullet.source_ids)
        return f"- {text} {citations} **{UNCONFIRMED_MARK}**".replace("  ", " ")
    label = f"**{TAG_LABELS[bullet.tag]}:** " if bullet.tag else ""
    return f"- {label}{text} {cite(bullet.source_ids)}".rstrip()


def with_core_figures(financials: list[Bullet]) -> list[Bullet]:
    """Financials plus a "not found" line for each core figure they don't cover. An
    empty section stays empty: the writer failed, and the page says so instead."""
    if not financials:
        return financials
    # "Not found" only for core figures: Ramp's brief listed six empty slots (clutter).
    core = {label.lower() for label in (*CORE_FIGURES, *PRIVATE_FIGURES, "Market cap")}
    found = " ".join(b.text for b in financials if b.tag != "unavailable")
    # Private rounds are old news for a public company, so its gap to show is the market cap.
    real = {label_of(b) for b in financials if b.tag != "unavailable"}
    reports_publicly = bool(PUBLIC_REPORTING.search(found)) and "funding" not in real
    public = "market cap" in real or reports_publicly
    private = {label.lower() for label in PRIVATE_FIGURES}
    financials = [
        b
        for b in financials
        if b.tag != "unavailable"
        or (label_of(b) in core and not (public and label_of(b) in private))
    ]
    labels = {label_of(b) for b in financials}
    # A Funding line may give the valuation ("valuing the company at $60 billion"), and
    # then a "Valuation: not found" line under it would contradict it (Ramp).
    funding = " ".join(b.text.lower() for b in financials if label_of(b) == "funding")
    if "valu" in funding:
        labels.add("valuation")
    if public:
        wanted = (*CORE_FIGURES, "Market cap")
    else:
        wanted = CORE_FIGURES + (PRIVATE_FIGURES if "market cap" not in labels else ())
    return financials + [
        Bullet(text=f"{label}: not found in the sources checked", tag="unavailable")
        for label in wanted
        if label.lower() not in labels
    ]


def label_of(bullet: Bullet) -> str:
    """ "Revenue: $3.43 billion…" -> "revenue"."""
    return bullet.text.partition(":")[0].strip().lower()


def shared_sources(bullets: list[Bullet]) -> list[int] | None:
    """The source ids, if two or more bullets all cite exactly the same ones."""
    cited = {tuple(b.source_ids) for b in bullets}
    if len(bullets) >= 2 and len(cited) == 1 and (only := cited.pop()):
        return list(only)
    return None


def names(contact: PersonContact, bullet: Bullet) -> bool:
    """Whether this People line is about this contact's person."""
    name = contact.name.strip().lower()
    return bool(name) and name in bullet.text.lower()


def render_person(bullet: Bullet, contacts: list[PersonContact], cite: Citer) -> str:
    """A People line, plus an email only if a source published one.

    Nothing is added when none was found: across real briefs that was nearly everyone,
    and a "not found" on every line was clutter (the owner's feedback)."""
    contact = next((c for c in contacts if names(c, bullet)), None)
    parts = [render_bullet(bullet, cite)]  # first, so its sources are numbered first
    if contact:
        parts.append(f"Email: {one_line(contact.email)} {cite(contact.source_ids)}")
    return " · ".join(parts)


def render_channels(channels: list[CompanyChannel], cite: Citer) -> list[str]:
    """Emails and phone numbers by team: one on the team's line, several as a sublist
   . Teams with none are left out (no blank lines), and one line says so if
    nothing was found at all."""
    lines = []
    for channel in CONTACT_CHANNELS:
        found = [c for c in channels if c.channel == channel][:MAX_DETAILS_PER_CHANNEL]
        details = [f"{one_line(c.label)}: {one_line(c.value)} {cite(c.source_ids)}" for c in found]
        title = f"- **{CHANNEL_TITLES[channel]}:**"
        if len(details) == 1:
            lines.append(f"{title} {details[0]}")
        elif details:
            lines += [title] + [f"    - {detail}" for detail in details]
    return lines or [NO_CHANNELS]


def render_section(
    section: str, brief: Brief, contacts: list[PersonContact], cite: Citer
) -> list[str]:
    """One section's lines: its bullets, or a line saying nothing was found."""
    lines: list[str] = []
    bullets = getattr(brief, section)
    if section == "financials":
        bullets = with_core_figures(bullets)
        if brief.financial_summary:
            lines += [f"**What this means (analysis):** {one_line(brief.financial_summary)}", ""]
    if shared := shared_sources(bullets):
        # Every item has the same source: cite it once instead of on every line.
        lines += [f"_All from {cite(shared)}_", ""]
        bullets = [b.model_copy(update={"source_ids": []}) for b in bullets]
    for bullet in bullets:
        if section == "people":
            lines.append(render_person(bullet, contacts, cite))
        else:
            lines.append(render_bullet(bullet, cite))
    if not bullets:
        lines.append("_No sourced information found._")
    return lines


def render_markdown(
    company: str,
    website: str,
    brief: Brief,
    sources: list[Source],
    removed_claims: list[str],
    errors: list[str],
    now: datetime | None = None,
    contacts: list[PersonContact] | None = None,
    channels: list[CompanyChannel] | None = None,
    cite: Citer | None = None,
    model_notes: list[str] | None = None,
) -> str:
    """Pass a Citer to learn which display number each source got (for the run log).
    `model_notes` say which steps a backup AI model wrote; they come first in the notes."""
    contacts, channels = contacts or [], channels or []
    cite = cite or Citer()
    now = now or datetime.now().astimezone()
    lines = [f"# {one_line(company)}", ""]
    lines += [f"{one_line(website)} · Brief generated {now:%Y-%m-%d}", ""]

    for section, title in SECTION_TITLES.items():
        lines += [f"## {title}", ""] + render_section(section, brief, contacts, cite) + [""]

    lines += [f"## {CHANNELS_TITLE}", ""] + render_channels(channels, cite) + [""]

    lines += ["## Questions to ask", ""]
    questions = [one_line(question) for question in brief.questions]
    lines += [f"{n}. {question}" for n, question in enumerate(questions, start=1)] or [
        "_No questions could be written from the sources._"
    ]
    lines.append("")

    notes = (
        (model_notes or [])
        + brief.caveats
        + [f"Removed by fact check: {claim}" for claim in removed_claims]
    )
    notes += [f"Step problem: {error}" for error in errors]
    if notes:
        lines += ["## Reliability notes", ""] + [f"- {one_line(note)}" for note in notes] + [""]

    by_id = {source.id: source for source in sources}
    lines += ["## Sources", ""]
    for source_id, number in sorted(cite.numbers.items(), key=lambda item: item[1]):
        source = by_id[source_id]
        details = [source.url]
        if source.published_date:
            details.append(f"published {one_line(source.published_date)}")
        if source.official:
            details.append("official company site")
        if is_stale(source, now):
            details.append("⚠ older than 12 months")
        lines.append(f"[{number}] {source_title(source.title)} — {' · '.join(details)}  ")
    return "\n".join(lines).rstrip() + "\n"


def render_review(company: str, review: ExpertReview, checks: list[dict]) -> str:
    """The expert review as readable Markdown for runs/. Internal: never shown to users."""
    lines = [
        f"# Internal review: {company}",
        "",
        "_Not shown to users. Written by the hidden startup-owner reviewer._",
        "",
        f"**Verdict:** {review.verdict.replace('_', ' ')}",
        "",
        "## Scores",
        "",
    ]
    for criterion in REVIEW_CRITERIA:
        score = getattr(review, criterion)
        lines.append(f"- **{criterion.replace('_', ' ')}: {score.score}/5** {score.reason}")
    lines += ["", "## Recommendations", ""]
    lines += [
        f"- **[{r.priority}] {r.section}:** {r.issue} → {r.suggestion}"
        for r in review.recommendations
    ] or ["- None"]
    lines += ["", "## Missing information", ""]
    lines += [
        f"- **{gap.kind.replace('_', ' ')}:** {gap.item} → {gap.suggestion}"
        for gap in review.missing_information
    ] or ["- None"]
    lines += ["", "## What the reviewer checked", ""]
    lines += [
        f"{n}. {check['action']} {check.get('args', '')} ({check.get('reason', '')})"
        for n, check in enumerate(checks, start=1)
    ] or ["- Nothing (the review fell back to a one-shot call)"]
    return "\n".join(lines) + "\n"
