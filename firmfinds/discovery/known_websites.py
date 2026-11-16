"""Websites of well-known companies, kept in the known_websites table (db/known_websites.sql).

2026-11-04: the AI's website suggestions vary from one lookup to the next, so "Meta"
sometimes gave meta.com, sometimes another company, sometimes nothing. Popular companies
must give the right site every time, so they are answered from this list, with no AI call.
A failure is never an error: the lookup just goes on to the AI.
"""

import logging
import re
from typing import Protocol

from firmfinds.core.models import WebsiteMatch
from firmfinds.core.urls import domain_of
from firmfinds.discovery.websites import COMPANY_SUFFIXES, normalized

logger = logging.getLogger(__name__)


class Store(Protocol):
    def run(self, query, values: tuple) -> list[tuple]: ...


def known_name_key(name: str) -> str:
    """The same key however the name is typed: "The Apple, Inc." and "apple" are "apple"."""
    return re.sub(r"^the ", "", normalized(COMPANY_SUFFIXES.sub("", name)))


class KnownWebsites:
    def __init__(self, store: Store):
        self.store = store

    def find(self, name: str) -> WebsiteMatch | None:
        try:
            rows = self.store.run(
                "SELECT company, website FROM known_websites WHERE name_key = %s",
                (known_name_key(name),),
            )
        except Exception as error:
            logger.warning("Couldn't read the known websites: %s", type(error).__name__)
            return None
        return WebsiteMatch(company=rows[0][0], website=rows[0][1]) if rows else None

    def listed(self, name: str, website: str) -> str | None:
        """The list's spelling of this exact company and website, or None when they aren't
        on it. Some big sites show bots a nearly empty page, so the check that a site
        mentions the company would refuse them (Accenture, Zara; 2026-11-04). The whole
        address must match, so no other site can pass as a listed one; if the list can't
        be read, the answer is None."""
        match = self.find(name)
        return match.company if match and domain_of(website) == match.website else None
