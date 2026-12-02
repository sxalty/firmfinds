"""The web server: create_app puts it together.

    uv run uvicorn firmfinds.web.app:app      then open http://127.0.0.1:8000

The addresses the page calls are in routes/, one file per area, and what they share (the
stores, the limits, who is asking) in server.py. Each prep sheet researches the job's
company as a brief (research/graph.py) and cuts the sheet from it (prep/pack.py): running
it and streaming its progress is in runs.py, the sheet as HTML in sheet_html.py, and each
page's title and the headers in pages.py.
"""

import os
import threading
from functools import partial

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from firmfinds.accounts.briefs import BriefStore, briefs_for
from firmfinds.accounts.prep_packs import PackStore, packs_for
from firmfinds.accounts.settings import SettingsStore, settings_for
from firmfinds.accounts.sign_in import SignIn, sign_in_from_env
from firmfinds.accounts.usage import PostgresStore, Usage, guest_salt, usage_from_env
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.discovery.websites import GetText
from firmfinds.jobs.sources import FetchJson, fetch_json
from firmfinds.research.run_stats import RunStatsStore, run_stats_for
from firmfinds.research.shared_links import LinkStore, links_for
from firmfinds.services import real_services
from firmfinds.web.pages import (
    FROM_ANOTHER_SITE,
    STATIC_DIR,
    BodyLimit,
    content_security_policy,
    security_headers,
)
from firmfinds.web.routes import account, dashboard, pages, practice, prep, saved, website
from firmfinds.web.runs import MakeServices, Refused
from firmfinds.web.server import Server

UNREADABLE_REQUEST = "FirmFinds couldn't read that request. Please reload the page and try again."


def admin_ids() -> set[str]:
    """Accounts that may see the dashboard: ADMIN_USER_IDS, comma-separated Supabase ids."""
    return {id.strip() for id in os.environ.get("ADMIN_USER_IDS", "").split(",") if id.strip()}


def shared_searches_for(store: object) -> SharedSearches | None:
    """On the live site (usage counts in Postgres), search results are also kept in the
    database, so they survive Render's free server sleeping; otherwise they aren't kept."""
    return SharedSearches(store) if isinstance(store, PostgresStore) else None


def with_shared_searches(
    make_services: MakeServices, shared: SharedSearches | None
) -> MakeServices:
    """The real services keep search results in `shared`; tests' fakes are left alone."""
    if make_services is real_services and shared is not None:
        return partial(real_services, shared_searches=shared)
    return make_services


# ----- What every answer carries -----


async def refused(request: Request, error: Refused) -> JSONResponse:
    return JSONResponse({"error": str(error)}, status_code=error.status_code)


async def unreadable(request: Request, error: RequestValidationError) -> JSONResponse:
    """A request in the wrong form gets a plain {"error": …} like every other refusal.
    FastAPI's own answer has no "error", so the page said FirmFinds "may be waking up"
    (audit, 2026-11-20: a spoken practice answer over the length limit). The details
    stay out: they would only describe the API to whoever sent it."""
    return JSONResponse({"error": UNREADABLE_REQUEST}, status_code=422)


async def page_not_found(request: Request, error: StarletteHTTPException) -> Response:
    """A person who mistypes an address gets a page with a way home; the page's own
    calls and files still get a plain error."""
    is_page = not request.url.path.startswith(("/api/", "/static/"))
    if error.status_code == 404 and is_page:
        return FileResponse(STATIC_DIR / "not-found.html", status_code=404)
    return await http_exception_handler(request, error)


async def browser_rules(request: Request, call_next):
    """Browsers must re-check the page and its script on every load, so nobody keeps
    using an old copy after the app changes (an old copy is what scrolled to the
    bottom on a citation click after that had been fixed). The API's answers are
    personal, so nothing may keep a copy of them. An API request that another website
    made the browser send (browsers label these) is refused before it does anything:
    an image or link on any page could otherwise start a run as its visitor (security
    cycle, 2026-11-09). Every response also carries the security headers."""
    is_api = request.url.path.startswith("/api/")
    if is_api and request.headers.get("sec-fetch-site") == "cross-site":
        response = JSONResponse({"error": FROM_ANOTHER_SITE}, status_code=403)
    else:
        response = await call_next(request)
    response.headers["Cache-Control"] = "no-store" if is_api else "no-cache"
    response.headers.update(request.app.state.headers)
    return response


# ----- The app -----


def create_app(
    make_services: MakeServices = real_services,
    usage: Usage | None = None,
    sign_in: SignIn | None = None,
    salt: str | None = None,
    briefs: BriefStore | None = None,
    shared_links: LinkStore | None = None,
    run_stats: RunStatsStore | None = None,
    admin_user_ids: set[str] | None = None,
    preferences: SettingsStore | None = None,
    known_websites: KnownWebsites | None = None,
    prep_packs: PackStore | None = None,
    job_boards: FetchJson = fetch_json,
    job_pages: GetText | None = None,
) -> FastAPI:
    """The app, from the real services and stores unless others are given (tests). Its
    settings come from the environment, and from .env on a laptop."""
    load_dotenv()
    # No /docs, /redoc or /openapi.json: they would show visitors every route and its inputs.
    app = FastAPI(title="FirmFinds", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)
    usage = usage or usage_from_env()
    shared_searches = shared_searches_for(usage.store)
    if shared_searches is not None:
        # Search results over a day old go when the server starts, too: a quiet spell left
        # them in place, since only a new search deleted them (core/shared_searches.py).
        threading.Thread(target=shared_searches.forget_old, daemon=True).start()
    if known_websites is None and isinstance(usage.store, PostgresStore):
        known_websites = KnownWebsites(usage.store)
    app.state.server = Server(
        make_services=with_shared_searches(make_services, shared_searches),
        usage=usage,
        sign_in=sign_in or sign_in_from_env(),
        salt=salt or guest_salt(),
        admins=admin_ids() if admin_user_ids is None else admin_user_ids,
        briefs=briefs or briefs_for(usage.store),
        shared_links=shared_links or links_for(usage.store),
        run_stats=run_stats or run_stats_for(usage.store),
        preferences=preferences or settings_for(usage.store),
        packs=prep_packs or packs_for(usage.store),
        known_websites=known_websites,
        job_boards=job_boards,
        job_pages=job_pages,
    )
    app.state.headers = security_headers(content_security_policy())
    app.exception_handler(Refused)(refused)
    app.exception_handler(RequestValidationError)(unreadable)
    app.exception_handler(StarletteHTTPException)(page_not_found)
    app.middleware("http")(browser_rules)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    for area in (pages, account, dashboard, prep, practice, saved, website):
        app.include_router(area.router)
    return app


app = create_app()
