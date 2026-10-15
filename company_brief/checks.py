"""Code checks that enforce the brief's rules without another LLM call.

- Every bullet in a factual section must cite a source that exists.
- Every number in a financial bullet must appear in a sourced fact,
  so the writer cannot invent or round figures.
- Every development and deal has a year; one without is left out (dates make them
  informative; undated ones read as generated).
- Growth bullets are always labeled as analysis.
- "Reported" and "Estimate" labels appear only on financial bullets.
- Each person appears once in People to know, with every title, and only if a source
  gives one: a line with no title or a vague one ("leadership") is left out, because a
  name alone doesn't help (no blank lines; show it or remove it).
- No email address or phone number appears in the writer's text; contact details
  come only from check_contacts, which keeps a URL or email only if a cited
  source shows it exactly.
"""

import re

from company_brief.models import (
    CITED_SECTIONS,
    Brief,
    Bullet,
    CompanyChannel,
    Fact,
    PersonContact,
    Source,
)
from company_brief.urls import is_official, same_page

NUMBER_PATTERN = re.compile(r"\d+(?:[.,]\d+)*")
YEAR = re.compile(r"\b(?:19|20)\d\d\b")
DATED_SECTIONS = ("developments", "deals")
# "Reported" and "Estimate" describe figures, so they only belong in Financial transparency.
FINANCIAL_ONLY_TAGS = ("reported", "estimate")
EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_PATTERN = re.compile(r"\+?\(?\d{1,4}\)?(?:[\s.-]\(?\d{2,4}\)?){2,4}")
MIN_PHONE_DIGITS = 9
# How close a person's surname must be to an email for it to count as theirs.
NAME_WINDOW = 300


def numbers_in(text: str) -> set[str]:
    """Numbers in text with thousands separators removed: '$1,234.5' -> {'1234.5'}."""
    return {match.replace(",", "") for match in NUMBER_PATTERN.findall(text)}


def check_brief(brief: Brief, facts: list[Fact], sources: list[Source]) -> tuple[Brief, list[str]]:
    """Return a cleaned copy of the brief and a description of each removed claim."""
    valid_ids = {source.id for source in sources}
    fact_numbers: set[str] = set()
    for fact in facts:
        fact_numbers |= numbers_in(f"{fact.claim} {fact.date or ''}")

    removed: list[str] = []
    cleaned = brief.model_copy(deep=True)

    for section in CITED_SECTIONS:
        kept: list[Bullet] = []
        for bullet in getattr(cleaned, section):
            bullet.source_ids = sorted({i for i in bullet.source_ids if i in valid_ids})
            if section != "financials" and bullet.tag in FINANCIAL_ONLY_TAGS:
                bullet.tag = ""
            if contact_detail_in(bullet.text):
                # The note is shown in the brief, so it must not repeat the detail.
                removed.append(f"{section}: a bullet containing an email or phone number")
            elif bullet.tag == "unavailable":
                bullet.source_ids = []
                kept.append(bullet)
            elif not bullet.source_ids:
                removed.append(f"{section}: no valid source for “{bullet.text}”")
            elif section in DATED_SECTIONS and not YEAR.search(bullet.text):
                continue  # undated: left out quietly, like people without a title
            elif section == "financials" and (
                unsupported := numbers_in(bullet.text) - fact_numbers
            ):
                removed.append(
                    f"financials: {', '.join(sorted(unsupported))} not found in any sourced "
                    f"fact, in “{bullet.text}”"
                )
            else:
                kept.append(bullet)
        setattr(cleaned, section, kept)

    for bullet in cleaned.growth:
        bullet.tag = "analysis"
        bullet.source_ids = sorted({i for i in bullet.source_ids if i in valid_ids})

    cleaned.people = merge_people(cleaned.people)
    return cleaned, removed


NO_TITLE = "title not found in sources"
# Not titles: a leadership page that lists someone without a title produced "Adam
# Blitzer, leadership".
VAGUE_TITLES = {
    "leader",
    "leadership",
    "leadership role",
    "leadership team",
    "member of the leadership team",
    "executive",
    "executive team",
    "management",
    "management team",
    "team member",
}


def merge_people(people: list[Bullet]) -> list[Bullet]:
    """One line per person with a title: 'Name, Title' lines with the same name become one
    line with every title and every source; people with no title are left out."""
    merged: dict[str, tuple[str, list[str], set[int]]] = {}
    for bullet in people:
        name, _, title = (part.strip() for part in bullet.text.partition(","))
        if title.lower().rstrip(".") in VAGUE_TITLES:
            title = NO_TITLE
        _, titles, ids = merged.setdefault(name.lower(), (name, [], set()))
        if title and title.lower() not in (t.lower() for t in titles):
            titles.append(title)
        ids.update(bullet.source_ids)
    result = []
    for name, titles, ids in merged.values():
        real = [t for t in titles if t.lower() != NO_TITLE]
        if real:
            result.append(Bullet(text=f"{name}, {'; '.join(real)}", source_ids=sorted(ids)))
    return result


def contact_detail_in(text: str) -> str | None:
    """An email address or phone number in text, if any."""
    if email := EMAIL_PATTERN.search(text):
        return email.group()
    for match in PHONE_PATTERN.finditer(text):
        if sum(char.isdigit() for char in match.group()) >= MIN_PHONE_DIGITS:
            return match.group()
    return None


def shown_in(value: str, source: Source) -> bool:
    """The source is this page, or prints this exact URL or email."""
    return same_page(value, source.url) or value.lower() in source.content.lower()


def near_name(email: str, surname: str, sources: list[Source]) -> bool:
    for source in sources:
        text = source.content.lower()
        start = text.find(email.lower())
        while start >= 0:
            if surname in text[max(0, start - NAME_WINDOW) : start + len(email) + NAME_WINDOW]:
                return True
            start = text.find(email.lower(), start + 1)
    return False


def check_contacts(
    contacts: list[PersonContact],
    channels: list[CompanyChannel],
    sources: list[Source],
    official_domain: str,
) -> tuple[list[PersonContact], list[CompanyChannel], list[str]]:
    """Keep only contact details a cited source shows exactly; nothing is guessed.

    - A profile URL must be a cited page or appear in one, with the person's surname.
    - A person's email must appear in a cited source near the person's surname.
    - A channel must be on the company's own domain (a page) or use it (an email).
    """
    by_id = {source.id: source for source in sources}
    removed: list[str] = []
    kept_contacts: list[PersonContact] = []
    for contact in contacts:
        if not contact.name.split():
            # Without a name, nothing ties the detail to a person (and an empty surname
            # would match every text).
            removed.append("contacts: a contact detail with no person's name")
            continue
        cited = [by_id[i] for i in contact.source_ids if i in by_id]
        surname = contact.name.split()[-1].lower()
        checked = contact.model_copy()
        if checked.profile_url and not (
            checked.profile_url.startswith("https://")
            and any(
                shown_in(checked.profile_url, s) and surname in f"{s.title} {s.content}".lower()
                for s in cited
            )
        ):
            removed.append(f"contacts: a profile link for {contact.name} not shown in its sources")
            checked.profile_url = None
        if checked.email and not (
            EMAIL_PATTERN.fullmatch(checked.email)
            and any(shown_in(checked.email, s) for s in cited)
            and near_name(checked.email, surname, cited)
        ):
            removed.append(f"contacts: an email for {contact.name} not shown in its sources")
            checked.email = None
        checked.source_ids = sorted({s.id for s in cited})
        if checked.profile_url or checked.email:
            kept_contacts.append(checked)

    kept_channels: list[CompanyChannel] = []
    for channel in channels:
        cited = [by_id[i] for i in channel.source_ids if i in by_id]
        value = channel.value.strip()
        if EMAIL_PATTERN.fullmatch(value):
            on_domain = is_official("https://" + value.split("@")[1], official_domain)
        else:
            on_domain = value.startswith("https://") and is_official(value, official_domain)
        if on_domain and any(shown_in(value, s) for s in cited):
            kept_channels.append(
                channel.model_copy(
                    update={"value": value, "source_ids": sorted({s.id for s in cited})}
                )
            )
        else:
            removed.append(
                f"channels: the {channel.channel} contact, not shown on the company's site"
            )
    return kept_contacts, kept_channels, removed
