"""What a saved brief keeps so later research on the same company can reuse it.

(2026-10-28: "optimize using less tavily and tokens"): researching a company again
should reuse what is still fresh. Saved with each signed-in brief, this record holds the
analysts' facts with a short passage from each fact's sources (so a reused fact can show
its quote and be checked again), the cited sources without their full pages, and the
published contact details. Later steps compare it with a new brief ("what changed") and
update only what goes stale quickly. Guests' briefs, kept in their browser, have none.
"""

from datetime import UTC, datetime

from firmfinds.core.models import ResearchState
from firmfinds.research.evidence import passages
from firmfinds.research.graph import all_sources
from firmfinds.research.update import RECORD_VERSION

MAX_PASSAGE_CHARS = 400
SOURCES_PER_FACT = 2


def research_record(state: ResearchState, now: datetime | None = None) -> dict:
    """The parts of a finished run worth reusing, as plain JSON."""
    sources = {source.id: source for source in all_sources(state)}
    facts = []
    for finding in state.get("findings", []):
        for fact in finding.facts:
            evidence = []
            for source_id in fact.source_ids[:SOURCES_PER_FACT]:
                if source := sources.get(source_id):
                    found = passages(fact.claim, source.content, count=1)
                    text = found[0][:MAX_PASSAGE_CHARS] if found else ""
                    evidence.append({"source_id": source_id, "text": text})
            facts.append(fact.model_dump() | {"evidence": evidence})
    contacts = state.get("contacts", []) + state.get("channels", [])
    cited = sorted(
        {source_id for fact in facts for source_id in fact["source_ids"]}
        | {source_id for contact in contacts for source_id in contact.source_ids}
    )
    now = now or datetime.now(UTC)
    previous = state.get("previous") or {}
    return {
        "version": RECORD_VERSION,
        "website": state["website"],
        "researched_at": now.isoformat(),
        # An update carries the last full research's date: after 2 weeks, research in full.
        # Records from before this field: the last brief's own date is its last full research.
        "full_research_at": previous.get("full_research_at")
        or previous.get("researched_at")
        or now.isoformat(),
        "facts": facts,
        "sources": [
            sources[i].model_dump(
                include={"id", "url", "title", "published_date", "official", "groups"}
            )
            for i in cited
            if i in sources
        ],
        "contacts": [contact.model_dump() for contact in state.get("contacts", [])],
        "channels": [channel.model_dump() for channel in state.get("channels", [])],
    }
