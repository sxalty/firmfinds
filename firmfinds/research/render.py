"""Turns a checked brief into Markdown with a numbered source list."""

import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

from firmfinds.core.models import (
    Brief,
    Bullet,
    Source,
)

SECTION_TITLES = {
    "tldr": "TL;DR",
    "financials": "Financial transparency",
    "developments": "Recent developments",
    "deals": "Past business deals",
    "people": "People to know",
}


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
}
# After a line's citations, not before it: a bold label opening a line that is nearly all
# confirmed read as an alarm (2026-11-08; three of Datadog's five TL;DR lines).
UNCONFIRMED_MARK = "⚠ Partly confirmed"
# More words the brief's Markdown is read back by (prep/pack.py, web/sheet_html.py),
# written once so the brief and what reads it can't drift apart.
SOURCES_TITLE = "Sources"
NOTES_TITLE = "Reliability notes"
GENERATED = " · Brief generated "
ANALYSIS_LABEL = "What this means (analysis)"
ALL_FROM = "All from"  # "_All from [3]_": every line of a section cites the same source
REMOVED_NOTE = "Removed by fact check:"
STEP_PROBLEM = "Step problem:"

STALE_AFTER = timedelta(days=365)
# Always shown, found or not, so readers see what is missing instead of guessing (on
# 2026-10-28; Ramp's brief had no profitability line at all). Funding, valuation and market
# cap went with the rest of the checklist no prep sheet showed (2026-11-19).
CORE_FIGURES = ("Revenue", "Profitability")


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
    """Financials plus a "not found" line for each core figure they don't cover, and no
    other "not found" line: Ramp's brief listed six empty slots (clutter). An empty
    section stays empty: the writer failed, and the page says so instead."""
    if not financials:
        return financials
    core = {label.lower() for label in CORE_FIGURES}
    financials = [b for b in financials if b.tag != "unavailable" or label_of(b) in core]
    labels = {label_of(b) for b in financials}
    return financials + [
        Bullet(text=f"{label}: not found in the sources checked", tag="unavailable")
        for label in CORE_FIGURES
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


def render_section(section: str, brief: Brief, cite: Citer) -> list[str]:
    """One section's lines: its bullets, or a line saying nothing was found."""
    lines: list[str] = []
    bullets = getattr(brief, section)
    if section == "financials":
        bullets = with_core_figures(bullets)
        if brief.financial_summary:
            lines += [f"**{ANALYSIS_LABEL}:** {one_line(brief.financial_summary)}", ""]
    if shared := shared_sources(bullets):
        # Every item has the same source: cite it once instead of on every line.
        lines += [f"_{ALL_FROM} {cite(shared)}_", ""]
        bullets = [b.model_copy(update={"source_ids": []}) for b in bullets]
    for bullet in bullets:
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
    cite: Citer | None = None,
    model_notes: list[str] | None = None,
) -> str:
    """Pass a Citer to learn which display number each source got (for the run log).
    `model_notes` say which steps a backup AI model wrote; they come first in the notes."""
    cite = cite or Citer()
    now = now or datetime.now().astimezone()
    lines = [f"# {one_line(company)}", ""]
    lines += [f"{one_line(website)}{GENERATED}{now:%Y-%m-%d}", ""]

    for section, title in SECTION_TITLES.items():
        lines += [f"## {title}", ""] + render_section(section, brief, cite) + [""]

    notes = (
        (model_notes or [])
        + brief.caveats
        + [f"{REMOVED_NOTE} {claim}" for claim in removed_claims]
    )
    notes += [f"{STEP_PROBLEM} {error}" for error in errors]
    if notes:
        lines += [f"## {NOTES_TITLE}", ""] + [f"- {one_line(note)}" for note in notes] + [""]

    by_id = {source.id: source for source in sources}
    lines += [f"## {SOURCES_TITLE}", ""]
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
