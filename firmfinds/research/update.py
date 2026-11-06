"""Update mode: research a company again from its last brief, spending less.

(2026-10-28: "optimize using less tavily and tokens"; full research after 2 weeks).
When an account's last brief on the company is 1 day to 2 weeks past its last full
research, a run reuses that brief's research record (research/history.py) for what
changes slowly and searches only for what changes fast:
    reused     overview and people facts, contacts, and their sources' cited passages
    searched   new financial results, news, and deals, limited to the past week or month
    skipped    reading the company's own site, the overview and people analysts, and the
               hidden reviewer
The writer, code checks, and fact-checker run as usual over old and new facts together.
"""

from datetime import UTC, datetime, timedelta

from firmfinds.core.models import (
    AnalystFindings,
    CompanyChannel,
    Fact,
    PersonContact,
    ResearchGroup,
    SearchQuery,
    Source,
)
from firmfinds.core.urls import domain_of

RECORD_VERSION = 1  # of the saved research record (research/history.py)

UPDATE_AFTER = timedelta(days=1)  # sooner, the page offers the saved brief for free
FULL_AFTER = timedelta(days=14)
UPDATED_GROUPS: tuple[ResearchGroup, ...] = ("financials", "news_deals")
# Measured on Datadog (2026-10-28): with every new page routed to both analysts and 3 extra
# searches each, an update used 174,000 tokens, nearly a full run's. Each analyst now
# reads only its own searches' pages, at most this many, and may search or read once more.
UPDATE_SOURCES_PER_GROUP = 4
UPDATE_TOOL_CALLS = 1


def researched_at(record: dict, field: str = "researched_at") -> datetime:
    return datetime.fromisoformat(record.get(field) or record["researched_at"])


def site_of(website: str) -> str:
    """ "acme.example" or "https://www.acme.example/about" -> "acme.example"."""
    return domain_of(website if "://" in website else f"https://{website}")


def same_website(record: dict | None, website: str) -> bool:
    """Whether a saved record is about this website. The same name on another website may
    be another company, so nothing of the record applies to it. An old or damaged record
    that doesn't say can't be told apart, so it doesn't count."""
    saved = record.get("website") if isinstance(record, dict) else None
    return isinstance(saved, str) and bool(saved) and site_of(saved) == site_of(website)


def can_update(record: dict | None, website: str, now: datetime | None = None) -> bool:
    """Whether this run may update the record instead of researching in full. A damaged
    record means full research, not an error: it was saved by an earlier version of the
    app, and a reader shouldn't lose a brief, or a use, over it."""
    if not record or record.get("version") != RECORD_VERSION or not record.get("facts"):
        return False
    if not same_website(record, website):
        return False
    now = now or datetime.now(UTC)
    try:
        since_last = now - researched_at(record)
        since_full = now - researched_at(record, "full_research_at")
        reused_sources(record)
        usable = bool(reused_findings(record).facts)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    return usable and since_last >= UPDATE_AFTER and since_full < FULL_AFTER


def update_queries(company: str, record: dict, now: datetime | None = None) -> list[SearchQuery]:
    """Three searches for what changes fast, limited to results since the last brief."""
    age = (now or datetime.now(UTC)) - researched_at(record)
    recent = "week" if age <= timedelta(days=7) else "month"
    return [
        SearchQuery(
            group="financials",
            query=f"{company} quarterly results revenue guidance",
            time_range=recent,
        ),
        SearchQuery(group="news_deals", query=f"{company} news", topic="news", time_range=recent),
        SearchQuery(
            group="news_deals", query=f"{company} acquisition partnership deal", time_range=recent
        ),
    ]


def new_ids(record: dict) -> dict[int, int]:
    """The record's source ids renumbered 1, 2, 3…; new sources are numbered after."""
    return {source["id"]: n for n, source in enumerate(record.get("sources", []), start=1)}


def reused_sources(record: dict) -> list[Source]:
    """The record's sources with only the passages it cited, plus the contact details it
    showed, so reused facts keep their quotes and contacts pass the usual checks."""
    ids = new_ids(record)
    texts: dict[int, list[str]] = {n: [] for n in ids.values()}
    for fact in record.get("facts", []):
        for evidence in fact.get("evidence", []):
            if evidence.get("text") and evidence["source_id"] in ids:
                texts[ids[evidence["source_id"]]].append(evidence["text"])
    for contact in record.get("contacts", []) + record.get("channels", []):
        value = contact.get("email") or contact.get("value", "")
        for source_id in contact.get("source_ids", []):
            if source_id in ids:
                texts[ids[source_id]].append(
                    f"{contact.get('name') or contact.get('label', '')}: {value}"
                )
    return [
        Source(
            id=ids[source["id"]],
            url=source["url"],
            title=source["title"],
            groups=source.get("groups") or ["overview"],
            published_date=source.get("published_date"),
            official=source.get("official", False),
            content="\n".join(dict.fromkeys(texts[ids[source["id"]]])),
            reused=True,
        )
        for source in record.get("sources", [])
    ]


def renumbered(source_ids: list[int], ids: dict[int, int]) -> list[int]:
    return [ids[i] for i in source_ids if i in ids]


def reused_findings(record: dict) -> AnalystFindings:
    """The record's facts and contacts, citing the renumbered reused sources. Facts the
    updated analysts cover are kept too, so a brief still has them if nothing new is
    found; the writer prefers the newest figures."""
    ids = new_ids(record)
    facts = []
    for fact in record.get("facts", []):
        fields = {k: v for k, v in fact.items() if k != "evidence"}
        fields["source_ids"] = renumbered(fact["source_ids"], ids)
        if fields["source_ids"]:
            facts.append(Fact(**fields))
    contacts = [
        PersonContact(**(c | {"source_ids": renumbered(c["source_ids"], ids)}))
        for c in record.get("contacts", [])
    ]
    channels = [
        CompanyChannel(**(c | {"source_ids": renumbered(c["source_ids"], ids)}))
        for c in record.get("channels", [])
    ]
    return AnalystFindings(facts=facts, contacts=contacts, channels=channels)
