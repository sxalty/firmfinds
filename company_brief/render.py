"""Turns a checked brief into Markdown with a numbered source list."""

from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

from company_brief.models import (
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

TAG_LABELS = {
    "reported": "Reported",
    "estimate": "Estimate",
    "unavailable": "Not found in sources",
    "conflicting": "⚠ Sources conflict",
    "outdated": "⚠ May be outdated",
    "analysis": "Analysis",
    "unconfirmed": "⚠ Not fully confirmed by its source",
}

STALE_AFTER = timedelta(days=365)
NOT_FOUND = "not found in sources"
CHANNEL_TITLES = {
    "partnerships": "Partnerships",
    "sales": "Sales",
    "general": "Main contact",
}
MAX_DETAILS_PER_CHANNEL = 2
NO_CHANNELS = "No published email or phone number found in the sources checked."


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
    label = f"**{TAG_LABELS[bullet.tag]}:** " if bullet.tag else ""
    return f"- {label}{bullet.text} {cite(bullet.source_ids)}".rstrip()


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
        parts.append(f"Email: {contact.email} {cite(contact.source_ids)}")
    return " · ".join(parts)


def render_channels(channels: list[CompanyChannel], cite: Citer) -> list[str]:
    """Emails and phone numbers by team: one on the team's line, several as a sublist
   . Teams with none are left out (no blank lines), and one line says so if
    nothing was found at all."""
    lines = []
    for channel in CONTACT_CHANNELS:
        found = [c for c in channels if c.channel == channel][:MAX_DETAILS_PER_CHANNEL]
        details = [f"{c.label}: {c.value} {cite(c.source_ids)}" for c in found]
        title = f"- **{CHANNEL_TITLES[channel]}:**"
        if len(details) == 1:
            lines.append(f"{title} {details[0]}")
        elif details:
            lines += [title] + [f"    - {detail}" for detail in details]
    return lines or [NO_CHANNELS]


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
) -> str:
    """Pass a Citer to learn which display number each source got (for the run log)."""
    contacts, channels = contacts or [], channels or []
    cite = cite or Citer()
    now = now or datetime.now().astimezone()
    lines = [f"# {company}", "", f"{website} · Brief generated {now:%Y-%m-%d}", ""]

    for section, title in SECTION_TITLES.items():
        lines += [f"## {title}", ""]
        bullets = getattr(brief, section)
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
        lines.append("")

    lines += ["## How to reach them", ""] + render_channels(channels, cite) + [""]

    lines += ["## Questions to ask", ""]
    lines += [f"{n}. {question}" for n, question in enumerate(brief.questions, start=1)] or [
        "_No questions could be written from the sources._"
    ]
    lines.append("")

    notes = brief.caveats + [f"Removed by fact check: {claim}" for claim in removed_claims]
    notes += [f"Step problem: {error}" for error in errors]
    if notes:
        lines += ["## Reliability notes", ""] + [f"- {note}" for note in notes] + [""]

    by_id = {source.id: source for source in sources}
    lines += ["## Sources", ""]
    for source_id, number in sorted(cite.numbers.items(), key=lambda item: item[1]):
        source = by_id[source_id]
        details = [source.url]
        if source.published_date:
            details.append(f"published {source.published_date}")
        if source.official:
            details.append("official company site")
        if is_stale(source, now):
            details.append("⚠ older than 12 months")
        lines.append(f"[{number}] {source.title} — {' · '.join(details)}  ")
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
