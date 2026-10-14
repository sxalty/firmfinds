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
}

STALE_AFTER = timedelta(days=365)
NOT_FOUND = "not found in sources"
CHANNEL_TITLES = {
    "partnerships": "Partnerships",
    "integrations": "Integrations / marketplace",
    "sales": "Sales",
}
MAX_LINKS_PER_CHANNEL = 2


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


def render_bullet(bullet: Bullet) -> str:
    label = f"**{TAG_LABELS[bullet.tag]}:** " if bullet.tag else ""
    return f"- {label}{bullet.text} {cite(bullet.source_ids)}".rstrip()


def cite(source_ids: list[int]) -> str:
    return "".join(f"[{source_id}]" for source_id in source_ids)


def names(contact: PersonContact, bullet: Bullet) -> bool:
    """Whether this People line is about this contact's person."""
    name = contact.name.strip().lower()
    return bool(name) and name in bullet.text.lower()


def render_person(bullet: Bullet, contacts: list[PersonContact]) -> str:
    """A People line with its verified profile link and email, or 'not found in sources'."""
    contact = next((c for c in contacts if names(c, bullet)), None)
    profile = email = None
    if contact and contact.profile_url:
        profile = f"{contact.profile_url} {cite(contact.source_ids)}"
    if contact and contact.email:
        email = f"{contact.email} {cite(contact.source_ids)}"
    if profile or email:
        details = [f"Profile link: {profile or NOT_FOUND}", f"Email: {email or NOT_FOUND}"]
    else:
        details = [f"Profile link and email: {NOT_FOUND}"]
    return " · ".join([render_bullet(bullet), *details])


def render_channels(channels: list[CompanyChannel]) -> list[str]:
    lines = []
    for channel in CONTACT_CHANNELS:
        found = [c for c in channels if c.channel == channel][:MAX_LINKS_PER_CHANNEL]
        details = "; ".join(f"{c.label}: {c.value} {cite(c.source_ids)}" for c in found)
        lines.append(f"- **{CHANNEL_TITLES[channel]}:** {details or NOT_FOUND.capitalize()}")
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
) -> str:
    contacts, channels = contacts or [], channels or []
    now = now or datetime.now().astimezone()
    lines = [f"# {company}", "", f"{website} · Brief generated {now:%Y-%m-%d}", ""]

    for section, title in SECTION_TITLES.items():
        lines += [f"## {title}", ""]
        bullets = getattr(brief, section)
        render = (lambda b: render_person(b, contacts)) if section == "people" else render_bullet
        lines += [render(b) for b in bullets] or ["_No sourced information found._"]
        lines.append("")

    lines += ["## How to reach them", ""] + render_channels(channels) + [""]

    lines += ["## Questions to ask", ""]
    lines += [f"{n}. {question}" for n, question in enumerate(brief.questions, start=1)]
    lines.append("")

    notes = brief.caveats + [f"Removed by fact check: {claim}" for claim in removed_claims]
    notes += [f"Step problem: {error}" for error in errors]
    if notes:
        lines += ["## Reliability notes", ""] + [f"- {note}" for note in notes] + [""]

    cited_ids = {
        source_id
        for section in SECTION_TITLES
        for bullet in getattr(brief, section)
        for source_id in bullet.source_ids
    }
    shown = [c for c in contacts if any(names(c, bullet) for bullet in brief.people)]
    cited_ids |= {i for c in shown for i in c.source_ids}
    cited_ids |= {i for c in channels for i in c.source_ids}
    lines += ["## Sources", ""]
    for source in sources:
        if source.id not in cited_ids:
            continue
        details = [source.url]
        if source.published_date:
            details.append(f"published {source.published_date}")
        if source.official:
            details.append("official company site")
        if is_stale(source, now):
            details.append("⚠ older than 12 months")
        lines.append(f"[{source.id}] {source.title} — {' · '.join(details)}  ")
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
