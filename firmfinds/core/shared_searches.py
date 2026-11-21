"""Tavily search results kept for 24 hours in the database, shared by everyone's runs.

2026-11-03: the 24-hour search cache was a folder on the server's disk, which Render
wipes when the free server sleeps (after 15 minutes idle). On the live site, researching
a company twice in a day paid for every search twice. Kept in the search_cache table
(db/schema.sql), the results survive the server sleeping and restarting.

Rows hold only what Tavily returned for a query (public web results), never who searched.
Rows older than a day are deleted when a new one is saved, and when the server starts:
with no searches for a while, they used to stay well past the day Privacy and Terms
promises (audit, 2026-11-20).
"""

import json
import logging
from typing import Protocol

logger = logging.getLogger(__name__)


class Store(Protocol):
    def run(self, query, values: tuple) -> list[tuple]: ...


class SharedSearches:
    """Search results in the search_cache table. A failure is never an error: the search
    just goes to Tavily as if nothing was saved."""

    def __init__(self, store: Store):
        self.store = store

    def get(self, key: str, max_seconds: float) -> dict | None:
        try:
            rows = self.store.run(
                "SELECT response FROM search_cache WHERE key = %s"
                " AND saved_at > now() - make_interval(secs => %s)",
                (key, max_seconds),
            )
        except Exception as error:
            logger.warning("Couldn't read the shared search cache: %s", type(error).__name__)
            return None
        return rows[0][0] if rows else None

    def save(self, key: str, response: dict) -> None:
        try:
            self.store.run(
                "INSERT INTO search_cache (key, response) VALUES (%s, %s)"
                " ON CONFLICT (key) DO UPDATE SET response = excluded.response, saved_at = now()",
                (key, json.dumps(response)),
            )
        except Exception as error:
            logger.warning("Couldn't save to the shared search cache: %s", type(error).__name__)
            return
        self.forget_old()

    def forget_old(self) -> None:
        """Delete results over a day old."""
        try:
            self.store.run("DELETE FROM search_cache WHERE saved_at < now() - interval '1 day'", ())
        except Exception as error:
            logger.warning("Couldn't delete old shared searches: %s", type(error).__name__)
