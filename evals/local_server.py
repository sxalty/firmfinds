"""Run the app on a laptop without touching the live site's limits.

    uv run python -m evals.local_server

The same app and the same Supabase (saved briefs, the website list, the search cache), but
uses are counted in memory: on 2026-11-04, testing on a laptop used up firmfinds.com's
hourly website lookups, because both counted in one table. Only this file differs, so the
live site's code has no special case for laptops. Uses start over when this stops.
"""

import os
from functools import partial

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI

from firmfinds.accounts.briefs import briefs_for
from firmfinds.accounts.past_searches import past_searches_for
from firmfinds.accounts.prep_packs import packs_for
from firmfinds.accounts.saved_items import COMPANIES, JOBS, saved_for
from firmfinds.accounts.settings import settings_for
from firmfinds.accounts.usage import MemoryStore, PostgresStore, TavilyCreditsLeft, Usage
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.research.reports import reports_for
from firmfinds.research.run_stats import run_stats_for
from firmfinds.research.shared_links import links_for
from firmfinds.services import real_services
from firmfinds.web.app import create_app


def local_app(database_url: str, tavily_key: str | None = None) -> FastAPI:
    store = PostgresStore(database_url)
    return create_app(
        partial(real_services, shared_searches=SharedSearches(store)),
        usage=Usage(MemoryStore(), TavilyCreditsLeft(tavily_key)),
        briefs=briefs_for(store),
        shared_links=links_for(store),
        run_stats=run_stats_for(store),
        reports=reports_for(store),
        preferences=settings_for(store),
        saved_jobs=saved_for(store, JOBS),
        saved_companies=saved_for(store, COMPANIES),
        past_searches=past_searches_for(store),
        prep_packs=packs_for(store),
        known_websites=KnownWebsites(store),
    )


if __name__ == "__main__":
    load_dotenv()
    app = local_app(os.environ["DATABASE_URL"], os.environ.get("TAVILY_API_KEY"))
    print("Open http://127.0.0.1:8000 in your browser. Press Ctrl+C to stop.")
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
