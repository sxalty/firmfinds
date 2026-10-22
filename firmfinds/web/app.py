"""The web page: research a company or find companies, with live progress.

    uv run python -m firmfinds serve      then open http://127.0.0.1:8000

Each run streams Server-Sent Events to the page: "step" (progress in plain English),
then "brief" or "companies" (the result), "error", and finally "done". The research
stream ends as soon as the brief is sent; the internal review finishes in the
background. Only one run happens at a time, so a second click can't spend the free
credits twice.
"""

import contextlib
import html
import json
import queue
import re
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import markdown
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from firmfinds.accounts.limits import UsageLimits
from firmfinds.accounts.sign_in import SignIn, page_settings, sign_in_from_env
from firmfinds.accounts.usage import Person, Usage, UseKind, guest, guest_salt, usage_from_env
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import ResearchState
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.discovery.graph import (
    clean_criteria,
    describe_criteria,
    group_headings,
    match_view,
    nothing_local_note,
    run_discovery,
    save_discovery_run,
    sources_by_id,
)
from firmfinds.discovery.lookup import find_company_websites, lookup_budget
from firmfinds.research.checks import EMAIL_PATTERN, PRESS
from firmfinds.research.evidence import supporting_quote
from firmfinds.research.graph import (
    InvalidInput,
    all_sources,
    brief_problem,
    build_research_graph,
    check_website_belongs,
    clean_company_name,
    research_input,
    save_research_run,
)
from firmfinds.services import MissingKeyError, Services, discovery_budget, real_services

STATIC_DIR = Path(__file__).parent / "static"
BUSY = "Another search is still running. Please wait for it to finish, then try again."
USAGE_UNAVAILABLE = (
    "Couldn't check your remaining uses right now, so nothing was started. "
    "Please try again in a minute."
)

# Plain-English progress, by run-log step name. Steps not listed (the internal expert
# review) are never shown.
STAGES = {
    "0 waiting for the AI limit": "Waiting for the AI's per-minute limit",
    "1 fetch_profile": "Reading the company's website",
    "2 plan_queries": "Planning the searches",
    "3 search": "Searching the web",
    "4 select_sources": "Choosing the best sources",
    "5 extract_sources": "Reading the sources",
    "6 analyst (overview)": "Understanding the business",
    "6 analyst (financials)": "Checking the finances",
    "6 analyst (news_deals)": "Looking for news and deals",
    "6 analyst (people)": "Finding the right people",
    "7 write_brief": "Writing the brief",
    "8 check_brief": "Checking every claim has a source",
    "9 fact_check": "Fact-checking claims against their sources",
    "10 finalize": "Formatting",
    "D1 plan_queries": "Planning the searches",
    "D3 read_list_pages": "Reading company lists",
    "D4 discovery_expert": "Collecting companies",
    "D5 shortlist": "Shortlisting",
    "D6 classify": "Checking what each company does",
    "D7 estimate": "Estimating location and size",
    "D8 find_websites": "Finding websites",
    "D9 check_sites": "Visiting websites",
    "D10 finalize": "Formatting",
}


def stage_label(step_name: str) -> str | None:
    """'3 search (people)' -> 'Searching the web'; None for steps users don't see."""
    if step_name in STAGES:
        return STAGES[step_name]
    return next((label for name, label in STAGES.items() if step_name.startswith(name)), None)


# ----- Brief to HTML (the brief's text comes from web pages, so it is untrusted) -----

URL = re.compile(r"https://[^\s<>\"')\]]+")
CITATION = re.compile(r"\[(\d+)\]")
SOURCE_LINE = re.compile(r"^\[(\d+)\] (.*?) — (https://\S+)(.*?)\s*$")
HREF = re.compile(r'href="([^"]*)"')
# A phone number as the brief prints it: "+1 866 329 4466 (press 1 when it answers)".
PHONE = re.compile(
    r"(\+\d{1,3}(?: \d+)+)(" + re.escape(PRESS).replace(re.escape("{}"), r"(\d+)") + ")?"
)
BLOCK = re.compile(r"<(li|p)>(.*?)</\1>", re.DOTALL)
TAG = re.compile(r"<[^>]+>")

# What each label in the brief means, shown on hover.
TAG_TIPS = {
    "Reported": "Officially reported by the company, e.g. in an earnings release or filing.",
    "Estimate": "A third-party estimate, not a figure the company reported.",
    "Not found in sources": "We looked for this but didn't find it in the sources we read. "
    "It may still exist elsewhere.",
    "⚠ Sources conflict": "The sources disagree. Compare the cited sources before relying on it.",
    "⚠ May be outdated": "This information is more than 12 months old.",
    "Analysis": "The AI's interpretation of the cited facts, not an established fact.",
    "⚠ Not fully confirmed by its source": "The fact-checker found the main point in the "
    "cited source, but not every detail (such as a date or figure). Check the source.",
}


def link(url: str, text: str | None = None) -> str:
    url = url.rstrip(".,;:")
    return f'<a href="{url}" target="_blank" rel="noopener noreferrer">{text or url}</a>'


def safe_links(fragment: str) -> str:
    """Keep only https links, and drop images, whatever the text contained."""
    fragment = re.sub(r"<img[^>]*>", "", fragment)
    return HREF.sub(
        lambda m: m.group(0) if m.group(1).startswith("https://") else 'href="#"', fragment
    )


def copyable_contacts(fragment: str) -> str:
    """Emails and phone numbers copy themselves when clicked ("click to copy", not a
    separate button). Only text between tags is changed, never a tag's attributes."""

    def copyable(value: str) -> str:
        return (
            f'<button type="button" class="copy" data-copy="{value}" '
            f'data-tip="Click to copy">{value}</button>'
        )

    def phone(match: re.Match) -> str:
        number, instruction, _ = match.groups()
        extension = f'<span class="phone-extension">{instruction}</span>' if instruction else ""
        return copyable(number) + extension

    parts = re.split(r"(<[^>]+>)", fragment)
    for index, part in enumerate(parts):
        if part and not part.startswith("<"):
            parts[index] = PHONE.sub(phone, EMAIL_PATTERN.sub(lambda m: copyable(m.group()), part))
    return "".join(parts)


def parse_sources(sources_text: str) -> dict[str, dict[str, str]]:
    """The '[n] Title — url · details' lines at the end of a brief."""
    sources = {}
    for line in sources_text.splitlines():
        if match := SOURCE_LINE.match(line.strip()):
            number, title, url, details = match.groups()
            sources[number] = {
                "title": title,
                "url": url,
                "site": url.split("/")[2].removeprefix("www."),
                "details": details.strip(" ·"),
            }
    return sources


def brief_html(markdown_text: str, contents: dict[str, str] | None = None) -> dict[str, Any]:
    """The brief as safe HTML, plus each source's preview data for hovering.

    Each citation links straight to its source and carries the sentence from that source
    that best supports the claim it follows. `contents` maps source URLs to their text:
    URLs, because the numbers in the brief are display numbers, not internal source ids.
    """
    contents = contents or {}
    body, _, sources_text = markdown_text.partition("\n## Sources\n")
    sources = parse_sources(sources_text)

    def citation(number: str, claim: str) -> str:
        if number not in sources:
            return f"[{number}]"
        quote = supporting_quote(claim, contents.get(sources[number]["url"], ""))
        quote_attribute = f' data-quote="{html.escape(quote, quote=True)}"' if quote else ""
        return (
            f'<a class="citation" href="{html.escape(sources[number]["url"], quote=True)}" '
            f'target="_blank" rel="noopener noreferrer" data-source="{number}"'
            f"{quote_attribute}>[{number}]</a>"
        )

    def cite_block(match: re.Match) -> str:
        claim = html.unescape(TAG.sub("", match.group(2)))
        inner = CITATION.sub(lambda m: citation(m.group(1), claim), match.group(2))
        return f"<{match.group(1)}>{inner}</{match.group(1)}>"

    body_html = markdown.markdown(html.escape(body, quote=False))
    body_html = URL.sub(lambda m: link(m.group(0)), body_html)
    body_html = copyable_contacts(body_html)
    body_html = BLOCK.sub(cite_block, body_html)
    for label, tip in TAG_TIPS.items():
        body_html = body_html.replace(
            f"<strong>{label}:</strong>",
            f'<strong class="tag" tabindex="0" data-tip="{html.escape(tip, quote=True)}">'
            f"{label}:</strong>",
        )
    items = "".join(
        f'<li id="src-{number}"><span class="source-number">[{number}]</span> '
        f"{link(html.escape(source['url'], quote=True), html.escape(source['title']))} "
        f'<span class="source-details">{html.escape(source["details"])}</span></li>'
        for number, source in sources.items()
    )
    sources_html = f'<h2>Sources</h2><ol class="sources">{items}</ol>' if items else ""
    return {"html": safe_links(body_html + sources_html), "sources": sources}


# ----- Running a graph and streaming its progress -----

MakeServices = Callable[[str, Budget | None, RunLog], Services]


def default_services(label: str, budget: Budget | None, log: RunLog) -> Services:
    return real_services(label, budget, log)


def sse(kind: str, data: dict[str, Any]) -> str:
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n"


def friendly_error(error: Exception) -> str:
    if isinstance(error, MissingKeyError):
        return f"The app isn't set up yet: {error}"
    if isinstance(error, BudgetExceeded):
        return f"This search hit its free-tier limit ({error}). Try again later."
    if isinstance(error, InvalidInput):
        return str(error)
    return "Something went wrong while searching. Please try again in a minute."


def begin_run(
    lock: threading.Lock, start_use: Callable[[], str | Callable[[float], None]]
) -> JSONResponse | Callable[[float], None]:
    """Take the one-run lock and record the use. Returns a function that saves the run's
    credits when it ends, or the response that says why it can't start (lock released)."""
    if not lock.acquire(blocking=False):
        return JSONResponse({"error": BUSY}, status_code=429)
    try:
        started = start_use()
    except Exception:
        lock.release()
        return JSONResponse({"error": USAGE_UNAVAILABLE}, status_code=503)
    if isinstance(started, str):
        lock.release()
        return JSONResponse({"error": started}, status_code=429)
    return started


def stream_run(
    lock: threading.Lock,
    make_services: MakeServices,
    label: str,
    budget: Budget | None,
    work: Callable[[Services, Callable[[str, dict], None]], None],
    start_use: Callable[[], str | Callable[[float], None]],
) -> Response:
    """Run `work` in the background and stream its events; one run at a time, and only
    within the usage limits. `start_use` records the use and returns a function that saves
    the credits it cost, or returns why it can't start."""
    save_credits = begin_run(lock, start_use)
    if isinstance(save_credits, JSONResponse):
        return save_credits
    events: queue.Queue[tuple[str, dict]] = queue.Queue()

    def emit(kind: str, data: dict) -> None:
        events.put((kind, data))

    def watch(phase: str, step: StepRecord) -> None:
        if stage := stage_label(step.name):
            emit("step", {"phase": phase, "stage": stage, "failed": bool(step.error)})

    def worker() -> None:
        services = None
        try:
            log = RunLog(label, echo=lambda _: None, watch=watch)
            services = make_services(label, budget, log)
            work(services, emit)
        except Exception as error:
            emit("error", {"message": friendly_error(error)})
        finally:
            lock.release()
            emit("done", {})
            if services:
                with contextlib.suppress(Exception):  # the run is over; the cost is extra
                    save_credits(services.budget.credits_used)

    threading.Thread(target=worker, daemon=True).start()

    def stream() -> Iterator[str]:
        while True:
            kind, data = events.get()
            yield sse("done" if kind == "finished" else kind, data)
            if kind in ("done", "finished"):
                return

    return StreamingResponse(stream(), media_type="text/event-stream")


def research_work(start: ResearchState) -> Callable:
    def work(services: Services, emit: Callable[[str, dict], None]) -> None:
        check_website_belongs(start, services)
        state: ResearchState = start
        sent = False
        for update in build_research_graph().stream(start, context=services, stream_mode="values"):
            state = cast(ResearchState, update)
            # Show the brief as soon as it exists; the internal review runs after it.
            if not sent and state.get("markdown") and (problem := brief_problem(state)):
                emit("error", {"message": problem})
                emit("finished", {})
                sent = True
            elif not sent and state.get("markdown"):
                contents = {source.url: source.content for source in all_sources(state)}
                emit(
                    "brief",
                    {
                        "company": state["company"],
                        "markdown": state["markdown"],
                        **brief_html(state["markdown"], contents),
                    },
                )
                emit("finished", {})  # the page is done; the review continues here
                sent = True
        if not sent:
            emit("error", {"message": "The brief couldn't be written. Please try again."})
        save_research_run(state, services)

    return work


def discovery_work(criteria) -> Callable:
    def work(services: Services, emit: Callable[[str, dict], None]) -> None:
        state = run_discovery(criteria, services)
        sources = sources_by_id(state)
        emit(
            "companies",
            {
                "criteria": describe_criteria(criteria),
                "location": criteria.location,
                "headings": group_headings(criteria.location),
                "companies": [match_view(m, sources) for m in state.get("matches", [])],
                "note": nothing_local_note(criteria, state.get("matches", [])),
            },
        )
        save_discovery_run(state, services)

    return work


# ----- The app -----


# Long only because FastAPI's routes live inside it; each route is a few lines.
def create_app(  # noqa: C901
    make_services: MakeServices = default_services,
    limits: UsageLimits | None = None,
    usage: Usage | None = None,
    sign_in: SignIn | None = None,
    salt: str | None = None,
) -> FastAPI:
    app = FastAPI(title="FirmFinds")
    lock = app.state.run_lock = threading.Lock()
    limits = app.state.limits = limits or UsageLimits()
    usage = app.state.usage = usage or usage_from_env()
    sign_in = sign_in or sign_in_from_env()
    salt = salt or guest_salt()

    def person(request: Request) -> Person:
        """The signed-in account, or a guest known by network address (Render's proxy
        reports each visitor's address)."""
        address = request.client.host if request.client else "unknown"
        return sign_in.person(request.headers.get("authorization")) or guest(address, salt)

    def start_use(request: Request, kind: UseKind) -> Callable[[], str | Callable[[float], None]]:
        return lambda: usage.try_start(person(request), kind)

    @app.middleware("http")
    async def always_fresh(request, call_next):
        """Browsers must re-check the page and its script on every load, so nobody keeps
        using an old copy after the app changes (an old copy is what scrolled to the
        bottom on a citation click after that had been fixed)."""
        response = await call_next(request)
        if not request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/health")
    def health() -> dict:
        """Render checks this to know the app is up."""
        return {"status": "ok"}

    @app.get("/api/settings")
    def settings() -> dict:
        """What the page needs to offer sign-in (nothing secret)."""
        return page_settings()

    @app.get("/api/limits")
    def uses_left(request: Request) -> Response:
        try:
            return JSONResponse(usage.allowance(person(request)).as_json())
        except Exception:
            return JSONResponse({"error": USAGE_UNAVAILABLE}, status_code=503)

    @app.get("/api/research")
    def research(request: Request, company: str = "", website: str = "") -> Response:
        try:
            start = research_input(company, website)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        return stream_run(
            lock,
            make_services,
            start["company"],
            None,
            research_work(start),
            start_use(request, "research"),
        )

    @app.get("/api/website")
    def website(request: Request, company: str = "") -> Response:
        """Find the website for a company name. Quick, so it isn't held by the run lock."""
        try:
            name = clean_company_name(company)
            if refusal := limits.try_start("website"):
                return JSONResponse({"error": refusal}, status_code=429)
            services = make_services(name, lookup_budget(), RunLog(name, echo=lambda _: None))
            lookup = find_company_websites(name, services)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        except Exception as error:
            return JSONResponse({"error": friendly_error(error)}, status_code=503)
        return JSONResponse(lookup.model_dump())

    @app.get("/api/discover")
    def discover(
        request: Request, industry: str = "", location: str = "", size: str = ""
    ) -> Response:
        try:
            criteria = clean_criteria(industry, location, size or None)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        label = f"discover {criteria.industry} {criteria.location}"
        return stream_run(
            lock,
            make_services,
            label,
            discovery_budget(),
            discovery_work(criteria),
            start_use(request, "discover"),
        )

    return app


app = create_app()
