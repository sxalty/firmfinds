"""The company's Wikipedia article, as a steady extra source for the overview (TL;DR).

2026-11-03: "Let's go with Wikipedia as it is more stable". Wikipedia describes most
well-known companies plainly (what they do, products, customers, business model), where
the company's own pages praise themselves and search results vary between runs. It's
free and needs no key. The article goes to the overview analyst only: Wikipedia can be
months behind on leaders and figures, and one analyst writes both recent developments
and past deals, so old events could read as recent.

The company is found on Wikidata and used only if Wikidata's official website for it is
the one being researched, so a same-name organization (Meta Department in Colombia, for
Meta Platforms at meta.com) is never used. Companies without a matching article are
researched exactly as before.
"""

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from firmfinds.core.urls import domain_of
from firmfinds.discovery.websites import ROBOT_USER_AGENT, open_public_page

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
TIMEOUT_SECONDS = 8
CANDIDATES = 5
MIN_ARTICLE_CHARS = 300
MAX_ARTICLE_CHARS = 60_000
MAX_ANSWER_BYTES = 5_000_000  # an answer about five companies is a few hundred KB
TITLE_PREFIX = "Wikipedia: "

FetchJson = Callable[[str], Any]


@dataclass(frozen=True)
class Article:
    title: str  # e.g. "Wikipedia: Figma"
    url: str
    text: str


def fetch_json(url: str) -> Any:
    """A fixed public API's answer (Wikidata or Wikipedia), asked for as FirmFinds, only
    on the public internet, as every page FirmFinds reads (audit, 2026-11-20)."""
    request = urllib.request.Request(url, headers={"User-Agent": ROBOT_USER_AGENT})
    with open_public_page(request, TIMEOUT_SECONDS) as response:
        return json.loads(response.read(MAX_ANSWER_BYTES))


def api(base: str, **params: str) -> str:
    return f"{base}?{urllib.parse.urlencode(params | {'format': 'json'})}"


def official_sites(entity: dict) -> list[str]:
    """Wikidata's "official website" (P856) values for an item."""
    return [
        claim["mainsnak"]["datavalue"]["value"]
        for claim in entity.get("claims", {}).get("P856", [])
        if "datavalue" in claim.get("mainsnak", {})
    ]


def article_title(company: str, website: str, fetch: FetchJson) -> str | None:
    """The English Wikipedia title of the Wikidata item named like the company whose
    official website is this one; None if there is no such item or it has no article."""
    found = fetch(
        api(
            WIKIDATA_API,
            action="wbsearchentities",
            search=company,
            language="en",
            type="item",
            limit=str(CANDIDATES),
        )
    )
    ids = [item["id"] for item in found.get("search", [])]
    if not ids:
        return None
    entities = fetch(
        api(
            WIKIDATA_API,
            action="wbgetentities",
            ids="|".join(ids),
            props="claims|sitelinks",
            sitefilter="enwiki",
        )
    ).get("entities", {})
    wanted = domain_of(website if "://" in website else f"https://{website}")
    for entity_id in ids:  # in the search's order, best match first
        entity = entities.get(entity_id, {})
        title = entity.get("sitelinks", {}).get("enwiki", {}).get("title")
        if title and any(domain_of(site) == wanted for site in official_sites(entity)):
            return title
    return None


def find_article(company: str, website: str, fetch: FetchJson = fetch_json) -> Article | None:
    """The company's English Wikipedia article as plain text, or None."""
    title = article_title(company, website, fetch)
    if title is None:
        return None
    pages = fetch(
        api(
            WIKIPEDIA_API,
            action="query",
            prop="extracts",
            explaintext="1",
            redirects="1",
            titles=title,
        )
    )
    text = next(iter(pages.get("query", {}).get("pages", {}).values()), {}).get("extract", "")
    if len(text) < MIN_ARTICLE_CHARS:
        return None
    return Article(
        title=TITLE_PREFIX + title,
        url=f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}",
        text=text[:MAX_ARTICLE_CHARS],
    )
