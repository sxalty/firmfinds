"""The web server: every address the page calls, in create_app.

    uv run python -m firmfinds serve      then open http://127.0.0.1:8000

Each prep sheet researches the job's company as a brief (research/graph.py) and cuts the
sheet from it (prep/pack.py). Running it and streaming its progress is in runs.py, the sheet
as HTML in sheet_html.py, and the addresses and headers in pages.py.
"""

import contextlib
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Any, Literal

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from firmfinds.accounts.briefs import BriefStore, briefs_for
from firmfinds.accounts.prep_packs import PackStore, job_key, packs_for
from firmfinds.accounts.settings import BadSettings, SettingsStore, clean_settings, settings_for
from firmfinds.accounts.sign_in import SignIn, page_settings, sign_in_from_env
from firmfinds.accounts.usage import (
    Person,
    PostgresStore,
    Usage,
    UseKind,
    guest,
    guest_salt,
    usage_from_env,
)
from firmfinds.core.budget import Budget
from firmfinds.core.models import ResearchState
from firmfinds.core.run_log import RunLog
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.core.urls import host_of
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.discovery.lookup import find_company_websites, lookup_budget
from firmfinds.discovery.websites import GetText
from firmfinds.jobs.sources import FetchJson, fetch_json
from firmfinds.prep.posting import (
    NOTHING_GIVEN,
    PostingUnreadable,
    posting_view,
    read_posting,
)
from firmfinds.prep.posting import cleaned as check_posting_input
from firmfinds.prep.practice import (
    MAX_ANSWER_CHARS,
    MAX_COMPANY_FACTS,
    PracticeQuestion,
    answer_problem,
    review_answer,
)
from firmfinds.research.graph import (
    InvalidInput,
    clean_company_name,
    research_input,
)
from firmfinds.research.run_stats import (
    RunStatsStore,
    dashboard_data,
    refused_summary,
    run_stats_for,
)
from firmfinds.research.shared_links import LinkStore, links_for
from firmfinds.research.update import UPDATE_AFTER, can_update, same_website
from firmfinds.services import real_services
from firmfinds.web.pages import (
    FROM_ANOTHER_SITE,
    MOVED_TO_HOME,
    ROBOTS,
    SECURITY_TXT,
    STATIC_DIR,
    TOOL_PAGES,
    BodyLimit,
    content_security_policy,
    security_headers,
    sitemap,
    tool_page,
    visitor_address,
)
from firmfinds.web.runs import (
    GuestSheets,
    MakeServices,
    ReadPostings,
    Refused,
    RunSlots,
    friendly_error,
    prep_work,
    research_work,
    stream_run,
)


class AccountDeletion(BaseModel):
    confirm: str = ""


class PracticeAnswer(BaseModel):
    """One practice interview answer from the page (prep/practice.py). The page sends the
    sheet's own posting lines and values with it, since a guest's sheet is only in their
    browser; each is capped, and the AI is told they are text to compare with."""

    company: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=300)
    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(max_length=MAX_ANSWER_CHARS)
    posting_lines: list[Annotated[str, Field(max_length=300)]] = Field(
        default_factory=list, max_length=20
    )
    values: list[Annotated[str, Field(max_length=300)]] = Field(default_factory=list, max_length=8)
    # For a follow-up: the question and answer it follows (one follow-up per question).
    earlier: str = Field(default="", max_length=MAX_ANSWER_CHARS + 500)
    # "why" for "Why do you want to work here?", judged against the sheet's company facts.
    kind: Literal["behavioral", "why"] = "behavioral"
    company_facts: list[Annotated[str, Field(max_length=400)]] = Field(
        default_factory=list, max_length=MAX_COMPANY_FACTS
    )


class PostingToRead(BaseModel):
    """What the page sends to Prep for a job: the job's link, or the whole posting pasted
    in. The page has one box and tells which it is (prep.js); prep/posting.py checks each."""

    link: str = ""
    text: str = ""


class PackClaim(BaseModel):
    """The token a guest's sheet came with (GuestSheets), sent once its reader has signed in."""

    claim: str = Field(min_length=1, max_length=100)


def admin_ids() -> set[str]:
    """Accounts that may see the dashboard: ADMIN_USER_IDS, comma-separated Supabase ids."""
    load_dotenv()
    return {id.strip() for id in os.environ.get("ADMIN_USER_IDS", "").split(",") if id.strip()}


class RequestRate:
    """At most `per_minute` requests a minute per visitor, for cheap routes that still read
    the database. Only the most recent `max_visitors` visitors are remembered, so made-up
    addresses can't grow it without end."""

    def __init__(self, per_minute: int, max_visitors: int = 5000, clock=time.monotonic):
        self.per_minute = per_minute
        self.max_visitors = max_visitors
        self.clock = clock
        self.recent: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self.lock:
            times = self.recent.pop(key, None) or deque()
            while times and times[0] <= now - 60:
                times.popleft()
            self.recent[key] = times  # re-added last: the dict keeps recent visitors at the end
            if len(self.recent) > self.max_visitors:
                del self.recent[next(iter(self.recent))]
            if len(times) >= self.per_minute:
                return False
            times.append(now)
            return True


TOO_MANY_REQUESTS = "Too many requests. Please wait a minute, then try again."


SIGN_IN_TO_SAVE = "Sign in to keep your prep sheets on any device."
POSTING_GONE = "That posting needs to be read again. Please press the button once more."
POSTING_FAILED = "Couldn't read the posting right now. Please try again in a minute."
PRACTICE_FAILED = (
    "Couldn't review your answer right now: the AI may be busy. Your answer is still here; "
    "try again in a minute."
)
PACK_NOT_FOUND = "That prep sheet isn't saved anymore. It may have been removed on another device."
CLAIM_GONE = "This prep sheet couldn't be saved to your account. Copy or download it to keep it."
PACKS_UNAVAILABLE = "Couldn't reach your saved prep sheets right now. Please try again in a minute."


SETTINGS_UNAVAILABLE = "Couldn't reach your settings right now. Please try again in a minute."
DELETE_CONFIRMATION = "delete my account"
TYPE_TO_DELETE = f'To delete your account, type "{DELETE_CONFIRMATION}".'
DASHBOARD_UNAVAILABLE = "Couldn't load the dashboard right now. Please try again in a minute."
UNREADABLE_REQUEST = "FirmFinds couldn't read that request. Please reload the page and try again."

USAGE_UNAVAILABLE = (
    "Couldn't check your remaining uses right now, so nothing was started. "
    "Please try again in a minute."
)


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


# Long only because FastAPI's routes live inside it; each route is a few lines.
def create_app(  # noqa: C901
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
    # No /docs, /redoc or /openapi.json: they would show visitors every route and its inputs.
    app = FastAPI(title="FirmFinds", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)
    runs = app.state.runs = RunSlots()
    # The page asks for uses left a few times per sheet; 30 a minute is far more than that.
    limits_rate = app.state.limits_rate = RequestRate(per_minute=30)
    known_rate = app.state.known_rate = RequestRate(per_minute=60)
    usage = app.state.usage = usage or usage_from_env()
    shared_searches = shared_searches_for(usage.store)
    make_services = with_shared_searches(make_services, shared_searches)
    if shared_searches is not None:
        # Search results over a day old go when the server starts, too: a quiet spell left
        # them in place, since only a new search deleted them (core/shared_searches.py).
        threading.Thread(target=shared_searches.forget_old, daemon=True).start()
    if known_websites is None and isinstance(usage.store, PostgresStore):
        known_websites = KnownWebsites(usage.store)
    briefs = app.state.briefs = briefs or briefs_for(usage.store)
    shared_links = app.state.shared_links = shared_links or links_for(usage.store)
    run_stats = app.state.run_stats = run_stats or run_stats_for(usage.store)
    preferences = app.state.preferences = preferences or settings_for(usage.store)
    packs = app.state.prep_packs = prep_packs or packs_for(usage.store)
    postings = app.state.postings = ReadPostings()
    guest_sheets = app.state.guest_sheets = GuestSheets()
    admins = admin_ids() if admin_user_ids is None else admin_user_ids
    sign_in = sign_in or sign_in_from_env()
    salt = salt or guest_salt()

    def person(request: Request) -> Person:
        """The signed-in account, or a guest known by network address."""
        signed_in = sign_in.person(request.headers.get("authorization"))
        return signed_in or guest(visitor_address(request), salt)

    def use(visitor: Person, kind: UseKind) -> None:
        """Record one use. Refused when the counts can't be read (503) or no use is left
        (429)."""
        try:
            refusal = usage.try_start(visitor, kind)
        except Exception:
            raise Refused(USAGE_UNAVAILABLE, 503) from None
        if refusal:
            raise Refused(refusal, 429)

    def allowed(visitor: Person, kind: UseKind) -> None:
        """Like `use`, refused when no use is left or the counts can't be read, but
        records nothing: the run records its use once it really starts."""
        try:
            refusal = usage.refusal(visitor, kind)
        except Exception:
            raise Refused(USAGE_UNAVAILABLE, 503) from None
        if refusal:
            raise Refused(refusal, 429)

    def charge_wrong_website(visitor: Person) -> None:
        """A website that turns out not to be the company's costs a website lookup, not a
        use; with no lookup left it costs the use, so trying sites is never free. Never
        hides the refusal itself."""
        with contextlib.suppress(Exception):
            if usage.try_start(visitor, "lookup"):
                usage.try_start(visitor, "research")

    @app.exception_handler(Refused)
    async def refused(request: Request, error: Refused) -> JSONResponse:
        return JSONResponse({"error": str(error)}, status_code=error.status_code)

    @app.exception_handler(RequestValidationError)
    async def unreadable(request: Request, error: RequestValidationError) -> JSONResponse:
        """A request in the wrong form gets a plain {"error": …} like every other refusal.
        FastAPI's own answer has no "error", so the page said FirmFinds "may be waking up"
        (audit, 2026-11-20: a spoken practice answer over the length limit). The details
        stay out: they would only describe the API to whoever sent it."""
        return JSONResponse({"error": UNREADABLE_REQUEST}, status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def page_not_found(request: Request, error: StarletteHTTPException) -> Response:
        """A person who mistypes an address gets a page with a way home; the page's own
        calls and files still get a plain error."""
        is_page = not request.url.path.startswith(("/api/", "/static/"))
        if error.status_code == 404 and is_page:
            return FileResponse(STATIC_DIR / "not-found.html", status_code=404)
        return await http_exception_handler(request, error)

    headers = security_headers(content_security_policy())

    @app.middleware("http")
    async def browser_rules(request, call_next):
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
        response.headers.update(headers)
        return response

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    def add_page(path: str, make_page: Callable[[], Response]) -> None:
        def page() -> Response:
            return make_page()

        # HEAD too: link checkers and uptime monitors ask with it.
        app.add_api_route(path, page, methods=["GET", "HEAD"], include_in_schema=False)

    # One page with one top bar everywhere; app.js picks the view from the address, and the
    # server gives each address its own title so search results describe the right page.
    for path in TOOL_PAGES:
        add_page(path, partial(tool_page, path))
    for path in MOVED_TO_HOME:
        add_page(path, partial(RedirectResponse, "/", status_code=301))
    add_page("/robots.txt", partial(PlainTextResponse, ROBOTS))
    add_page("/sitemap.xml", partial(Response, sitemap(), media_type="application/xml"))
    add_page("/.well-known/security.txt", partial(PlainTextResponse, SECURITY_TXT))

    # Browsers and search engines ask for this address on their own.
    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "favicon.ico")

    @app.get("/apple-touch-icon.png")
    def home_screen_icon() -> FileResponse:
        return FileResponse(STATIC_DIR / "apple-touch-icon.png")

    @app.get("/health")
    def health() -> dict:
        """Render checks this to know the app is up."""
        return {"status": "ok"}

    @app.get("/api/settings")
    def settings() -> dict:
        """What the page needs to offer sign-in (nothing secret)."""
        return page_settings()

    # ----- What the signed-in account keeps -----

    def account(request: Request) -> str:
        """The signed-in account's id; Refused for guests and for too many requests."""
        visitor = person(request)
        if not visitor.user_id:
            raise Refused(SIGN_IN_TO_SAVE, 401)
        if not limits_rate.allow(visitor.key):
            raise Refused(TOO_MANY_REQUESTS, 429)
        return visitor.user_id

    def or_unavailable(message: str, answer: Callable[[], Response]) -> Response:
        """The answer, or `message` with 503 when the database can't be reached."""
        try:
            return answer()
        except Exception:
            return JSONResponse({"error": message}, status_code=503)

    @app.get("/api/account/settings")
    def account_settings(request: Request) -> Response:
        user_id = account(request)
        return or_unavailable(SETTINGS_UNAVAILABLE, lambda: JSONResponse(preferences.get(user_id)))

    @app.put("/api/account/settings")
    def save_account_settings(request: Request, sent: dict[str, Any]) -> Response:
        user_id = account(request)
        try:
            cleaned = clean_settings(sent)
        except BadSettings as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        try:
            preferences.save(user_id, cleaned)
        except Exception:
            return JSONResponse({"error": SETTINGS_UNAVAILABLE}, status_code=503)
        return JSONResponse(cleaned)

    @app.post("/api/account/delete")
    def delete_account(request: Request, sent: AccountDeletion) -> Response:
        """Deletes the signed-in account and everything kept about it, once the reader has
        typed the confirmation; the page then signs out."""
        user_id = account(request)
        if sent.confirm.strip().lower() != DELETE_CONFIRMATION:
            return JSONResponse({"error": TYPE_TO_DELETE}, status_code=400)
        try:
            briefs.delete_all(user_id)
            packs.delete_all(user_id)
            preferences.delete_account(user_id)
        except Exception:
            return JSONResponse({"error": SETTINGS_UNAVAILABLE}, status_code=503)
        return JSONResponse({"deleted": True})

    @app.get("/api/dashboard")
    def dashboard(request: Request, days: int = 7) -> Response:
        """Cost and quality of recent runs (research/run_stats.py), for the accounts in
        ADMIN_USER_IDS only; anyone else is told there is no such page. There is no
        /dashboard address (2026-10-30: even a page saying "Not found." told visitors
        a dashboard existed): admins open it from a Dashboard button that /api/limits's
        "admin" field reveals to them only."""
        visitor = person(request)
        if not visitor.user_id or visitor.user_id not in admins:
            return JSONResponse({"error": "Not found."}, status_code=404)
        try:
            data = dashboard_data(
                run_stats,
                datetime.now(UTC),
                usage.credits_left(),
                usage.credit_reserve,
                usage.limits(),
                days,
            )
        except Exception:
            return JSONResponse({"error": DASHBOARD_UNAVAILABLE}, status_code=503)
        return JSONResponse(data)

    @app.get("/api/limits")
    def uses_left(request: Request) -> Response:
        visitor = person(request)
        if not limits_rate.allow(visitor.key):
            return JSONResponse({"error": TOO_MANY_REQUESTS}, status_code=429)
        try:
            allowance = usage.allowance(visitor).as_json()
        except Exception:
            return JSONResponse({"error": USAGE_UNAVAILABLE}, status_code=503)
        if visitor.user_id and visitor.user_id in admins:
            allowance["admin"] = True  # shows the Dashboard button; absent for everyone else
        return JSONResponse(allowance)

    def account_history(
        user_id: str | None, start: ResearchState, full: bool
    ) -> tuple[Callable[[dict], None] | None, tuple[dict, datetime] | None]:
        """(how to save the brief, the account's last brief on this company) for a run;
        both None for a guest. Sets `start["previous"]` when the run should be an update:
        the last brief is 1 day to 2 weeks past its last full research, unless `full`."""
        if not user_id:
            return None, None
        try:
            previous = briefs.latest(user_id, start["company"])
        except Exception:
            previous = None  # no comparison this time; the brief itself still runs
        record = previous[0].get("research") if previous else None
        if not same_website(record, start["website"]):
            previous = None  # maybe another company with this name: nothing to compare with
        if record and not full and can_update(record, start["website"]):
            start["previous"] = record
        return (lambda brief: briefs.save(user_id, brief["company"], brief)), previous

    # ----- Prep for a job (prep/): read the posting, then build the pack -----

    def note_refused(link: str, failed: bool = False) -> None:
        """A posting that couldn't be read, for the dashboard; never stops the answer."""
        with contextlib.suppress(Exception):
            run_stats.add(refused_summary(link, datetime.now(UTC), failed))

    @app.post("/api/prep/posting")
    def prep_posting(request: Request, sent: PostingToRead) -> Response:
        """A job posting's fixed fields, and a token to build its pack with. Quick, so it
        takes no run slot and no use; it counts as a website lookup (one small AI call)."""
        visitor = person(request)
        if not (sent.link.strip() or sent.text.strip()):
            return JSONResponse({"error": NOTHING_GIVEN}, status_code=400)
        try:
            # Checked before the lookup is counted, so a typing mistake costs nothing.
            check_posting_input(sent.link, sent.text)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        use(visitor, "lookup")
        try:
            log = RunLog("posting", echo=lambda _: None)
            services = make_services("posting", lookup_budget(), log)
            with services.log.step("P1 read_posting", sent.link or "pasted text") as step:
                posting = read_posting(
                    link=sent.link,
                    text=sent.text,
                    llm=services.llm,
                    step=step,
                    fetch=job_boards,
                    get=job_pages,
                )
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        except PostingUnreadable as error:
            note_refused(sent.link)
            return JSONResponse({"error": str(error)}, status_code=422)
        except Exception:
            note_refused(sent.link, failed=True)
            return JSONResponse({"error": POSTING_FAILED}, status_code=503)
        return JSONResponse(
            {
                "posting": posting_view(posting),
                "token": postings.keep(posting, visitor.key),
                "website": posting.website or None,
            }
        )

    @app.get("/api/prep")
    def prep(
        request: Request,
        posting: str = "",
        company: str = "",
        website: str = "",
        full: bool = False,
        found_by: str = "",
    ) -> Response:
        """A prep pack for a posting read a moment ago: one use, like a brief. The company
        is researched as a brief is (an update when that applies), unless the account's
        brief on it is under a day old: then the pack is cut from that, with no research.
        The use is recorded once the run has checked the company's website."""
        visitor = person(request)
        read = postings.get(posting, visitor.key)
        if read is None:
            return JSONResponse({"error": POSTING_GONE}, status_code=410)
        try:
            start = research_input(company or read.company, website)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        user_id = visitor.user_id
        save_brief, previous = account_history(user_id, start, full)
        recent = None
        if previous and not full and datetime.now(UTC) - previous[1] < UPDATE_AFTER:
            recent = previous
        job = replace(read, company=start["company"])
        key = job_key(job.link, job.company, job.role)

        def save_pack(account_id: str, pack: dict) -> dict:
            pack_id = packs.save(account_id, key, pack)
            return {} if pack_id is None else {"id": pack_id}

        def hold_guest_pack(pack: dict) -> dict:
            """Held in case the guest signs in before it arrives (GuestSheets)."""
            return {"claim": guest_sheets.keep(key, dict(pack))}

        def record_use() -> None:
            use(visitor, "research")

        research = (
            None
            if recent
            else research_work(
                start,
                save_brief,
                shared_links,
                known_websites,
                record_use=record_use,
                wrong_website=partial(charge_wrong_website, visitor),
            )
        )
        # How the website was found, for the dashboard: the server checks the posting and
        # the list itself; the page says whether its lookup searched, or it was typed.
        if read.website and host_of(read.website) == host_of(start["website"]):
            found_by = "posting"
        elif known_websites and known_websites.listed(start["company"], start["website"]):
            found_by = "list"
        return stream_run(
            runs,
            visitor.key,
            make_services,
            start["company"],
            None,
            prep_work(
                job,
                start["website"],
                research,
                recent,
                partial(save_pack, user_id) if user_id else hold_guest_pack,
                run_stats,
                found_by,
                record_use=record_use,
            ),
            partial(allowed, visitor, "research"),
        )

    @app.post("/api/practice")
    def practice(request: Request, sent: PracticeAnswer) -> Response:
        """Feedback on one practice interview answer: one AI call, no search credits, and
        its own hourly limit. Nothing is stored."""
        visitor = person(request)
        if problem := answer_problem(sent.answer):
            return JSONResponse({"error": problem}, status_code=400)
        use(visitor, "practice")
        asked = PracticeQuestion(
            company=sent.company,
            role=sent.role,
            question=sent.question,
            posting_lines=tuple(sent.posting_lines),
            values=tuple(sent.values),
            earlier=sent.earlier,
            kind=sent.kind,
            company_facts=tuple(sent.company_facts),
        )
        try:
            budget = Budget(max_credits=0, max_llm_calls=2, max_seconds=60)
            services = make_services("practice", budget, RunLog("practice", echo=lambda _: None))
            with services.log.step("Q1 practice_feedback", sent.question) as step:
                feedback = review_answer(asked, sent.answer, services.llm, step)
        except Exception:
            return JSONResponse({"error": PRACTICE_FAILED}, status_code=503)
        return JSONResponse(feedback.as_json())

    @app.get("/api/prep-packs")
    def saved_packs(request: Request) -> Response:
        user_id = account(request)
        return or_unavailable(
            PACKS_UNAVAILABLE,
            lambda: JSONResponse({"packs": [p.as_json() for p in packs.recent(user_id)]}),
        )

    # Before /api/prep-packs/{pack_id}, which would read "download" as an id.
    @app.get("/api/prep-packs/download")
    def download_saved_packs(request: Request) -> Response:
        """Every saved prep sheet's text, newest first, for Settings' Download all."""
        user_id = account(request)
        return or_unavailable(
            PACKS_UNAVAILABLE, lambda: JSONResponse({"texts": packs.texts(user_id)})
        )

    @app.post("/api/prep-packs/claim")
    def claim_guest_pack(request: Request, sent: PackClaim) -> Response:
        """A sheet whose run began before its reader signed in, saved to the account now
        (GuestSheets). It's let go only once saved, so a failed save can be tried again."""
        user_id = account(request)
        held = guest_sheets.get(sent.claim)
        if held is None:
            return JSONResponse({"error": CLAIM_GONE}, status_code=410)
        key, pack = held

        def answer() -> Response:
            pack_id = packs.save(user_id, key, pack)
            guest_sheets.forget(sent.claim)
            return JSONResponse({} if pack_id is None else {"id": pack_id})

        return or_unavailable(PACKS_UNAVAILABLE, answer)

    @app.get("/api/prep-packs/{pack_id}")
    def saved_pack(request: Request, pack_id: int) -> Response:
        user_id = account(request)

        def answer() -> Response:
            pack = packs.get(user_id, pack_id)
            if pack is None:
                return JSONResponse({"error": PACK_NOT_FOUND}, status_code=404)
            return JSONResponse(pack)

        return or_unavailable(PACKS_UNAVAILABLE, answer)

    @app.delete("/api/prep-packs/{pack_id}")
    def delete_saved_pack(request: Request, pack_id: int) -> Response:
        user_id = account(request)
        return or_unavailable(
            PACKS_UNAVAILABLE,
            lambda: JSONResponse({"deleted": int(packs.delete(user_id, pack_id))}),
        )

    @app.delete("/api/prep-packs")
    def delete_all_saved_packs(request: Request) -> Response:
        """Every prep sheet, and the company research kept to build the next ones from."""
        user_id = account(request)

        def answer() -> Response:
            deleted = packs.delete_all(user_id)
            briefs.delete_all(user_id)
            return JSONResponse({"deleted": deleted})

        return or_unavailable(PACKS_UNAVAILABLE, answer)

    @app.get("/api/website")
    def website(request: Request, company: str = "") -> Response:
        """Find the website for a company name. Quick, so it doesn't take a run slot."""
        try:
            name = clean_company_name(company)
            visitor = person(request)
            if known_websites:
                # Free, so it uses up no lookup (2026-11-04), but each one is a database
                # read, so it has its own limit per visitor.
                if not known_rate.allow(visitor.key):
                    return JSONResponse({"error": TOO_MANY_REQUESTS}, status_code=429)
                if match := known_websites.find(name):
                    return JSONResponse({"matches": [match.model_dump()], "did_you_mean": []})
            refusal = usage.try_start(visitor, "lookup")
            if refusal:
                return JSONResponse({"error": refusal}, status_code=429)
            services = make_services(name, lookup_budget(), RunLog(name, echo=lambda _: None))

            def may_search() -> bool:
                """The paid fallback search has its own, smaller limits."""
                return usage.try_start(visitor, "lookup_search") is None

            lookup = find_company_websites(name, services, may_search)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        except Exception as error:
            return JSONResponse({"error": friendly_error(error)}, status_code=503)
        # Whether the paid search ran, so the sheet's summary can say so (the dashboard).
        searched = services.budget.credits_used > 0
        return JSONResponse(lookup.model_dump(exclude={"unsure"}) | {"searched": searched})

    return app


app = create_app()
