"""Useful links shared by everyone's briefs, to spend fewer Tavily credits.

2026-10-29: "Reuse everyone's useful links and update it every time someone runs the
same company and it is more than a month apart." After a brief, the links it cited are
saved for the company, by search group. The next brief on the company, by anyone, within
MAX_AGE skips the overview, financials, and people searches and reads those links again
instead (the pages are read fresh; only the searching is saved). News and deals are always
searched: a month-old news search misses the month's news. Older links are replaced by
the next brief's.

Only public web links are stored, never who researched the company. Stored in the
shared_links table (db/schema.sql) when DATABASE_URL is set, else in memory.
"""

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from firmfinds.accounts.usage import PostgresStore
from firmfinds.core.models import ResearchGroup, ResearchState, SearchResult
from firmfinds.core.urls import domain_of

MAX_AGE = timedelta(days=30)
# Groups whose links stay useful for a month. Not news_deals: always searched fresh.
REUSED_GROUPS: tuple[ResearchGroup, ...] = ("overview", "financials", "people")
MAX_LINKS_PER_GROUP = 4
# Ranked above fresh search results (Tavily scores are 0 to 1): a cited page was useful.
SHARED_SCORE = 1.0


@dataclass(frozen=True)
class SavedLinks:
    links: list[SearchResult]
    saved_at: datetime


class LinkStore(Protocol):
    def get(self, company: str, website: str) -> SavedLinks | None: ...
    def save(self, company: str, website: str, links: list[SearchResult]) -> None: ...


def key_of(company: str, website: str) -> tuple[str, str]:
    """The same company whatever its capitals or "www.": ("datadog", "datadoghq.com")."""
    address = website if "://" in website else f"https://{website}"
    return " ".join(company.lower().split()), domain_of(address)


@dataclass
class MemoryLinks:
    """Shared links in memory, gone when the server stops (local runs and tests)."""

    rows: dict[tuple[str, str], SavedLinks] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def get(self, company: str, website: str) -> SavedLinks | None:
        with self.lock:
            return self.rows.get(key_of(company, website))

    def save(self, company: str, website: str, links: list[SearchResult]) -> None:
        with self.lock:
            self.rows[key_of(company, website)] = SavedLinks(links, self.clock())


class PostgresLinks:
    """Shared links in the shared_links table, one row per company and website."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def get(self, company: str, website: str) -> SavedLinks | None:
        rows = self.store.run(
            "SELECT links, saved_at FROM shared_links WHERE company_key = %s AND domain = %s",
            key_of(company, website),
        )
        if not rows:
            return None
        links = [SearchResult.model_validate(link) for link in rows[0][0]]
        return SavedLinks(links, rows[0][1])

    def save(self, company: str, website: str, links: list[SearchResult]) -> None:
        self.store.run(
            "INSERT INTO shared_links (company_key, domain, links) VALUES (%s, %s, %s)"
            " ON CONFLICT (company_key, domain)"
            " DO UPDATE SET links = excluded.links, saved_at = now()",
            (*key_of(company, website), json.dumps([link.model_dump() for link in links])),
        )


def links_for(usage_store: object) -> LinkStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresLinks(usage_store)
    return MemoryLinks()


def fresh_links(store: LinkStore, company: str, website: str, now: datetime) -> list[SearchResult]:
    """The company's saved links if they are under MAX_AGE old, else none."""
    saved = store.get(company, website)
    if saved is None or now - saved.saved_at > MAX_AGE:
        return []
    return saved.links


def useful_links(state: ResearchState) -> list[SearchResult]:
    """The pages the brief cited, by the reused groups each was routed to; not the
    company's own profile pages, which every brief reads anyway."""
    from firmfinds.research.graph import all_sources  # graph imports this module

    cited = set(state.get("display_numbers", {}))
    profile = set(state.get("profile_pages", {}))
    links: list[SearchResult] = []
    per_group: dict[str, int] = {}
    for source in all_sources(state):
        if source.id not in cited or source.url in profile:
            continue
        for group in source.groups:
            if group in REUSED_GROUPS and per_group.get(group, 0) < MAX_LINKS_PER_GROUP:
                per_group[group] = per_group.get(group, 0) + 1
                links.append(
                    SearchResult(
                        group=group,
                        query=f"saved {group} links",
                        url=source.url,
                        title=source.title,
                        snippet="",
                        score=SHARED_SCORE,
                        published_date=source.published_date,
                    )
                )
    return links
