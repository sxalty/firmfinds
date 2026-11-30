"""Running a prep sheet: one run per person, its progress streamed to the page.

The run streams Server-Sent Events to the page: "step" (progress in plain English), then
"pack" (the result), "error", and finally "done". The stream ends as soon as the sheet is
sent; saving the run's records finishes in the background.
Each person has one run at a time until its result is shown, and at most
MAX_RUNS_AT_ONCE run in all (RunSlots), so a second click can't spend the free credits
twice. A posting read a moment ago (ReadPostings) and a guest's new sheet (GuestSheets) are
each kept a while under a random token.
"""

import contextlib
import itertools
import json
import os
import queue
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any, cast

from dotenv import load_dotenv
from fastapi.responses import (
    Response,
    StreamingResponse,
)

from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import ResearchState
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.prep.company_pages import CompanyPages, company_pages
from firmfinds.prep.pack import (
    Pack,
    build_pack,
    job_lines,
)
from firmfinds.prep.posting import (
    Posting,
    posting_view,
)
from firmfinds.prep.practice import (
    MAX_COMPANY_FACTS,
)
from firmfinds.research.graph import (
    InvalidInput,
    WrongWebsite,
    all_sources,
    brief_problem,
    build_research_graph,
    check_website_belongs,
    save_research_run,
)
from firmfinds.research.history import research_record
from firmfinds.research.naming import same_letters
from firmfinds.research.run_stats import (
    RunStatsStore,
    sheet_summary,
)
from firmfinds.research.shared_links import LinkStore, fresh_links, useful_links
from firmfinds.services import MissingKeyError, Services
from firmfinds.web.sheet_html import (
    brief_html,
    pack_html,
)

BUSY = "Your other prep sheet is still running. Please wait for it to finish, then try again."
FULL = "FirmFinds is busy with other people's prep sheets. Please try again in a minute."
# Runs mostly wait on Tavily and the AI, so several at once are light for the server; what
# they may spend is limited by the uses (accounts/usage.py). MAX_RUNS_AT_ONCE in .env
# changes it. Measured 2026-10-29 with evals/parallel.py: 5 real briefs at once took 81 s
# in all (one alone takes 65-95 s) and raised memory from 209 to 286 MB (Render free: 512).
MAX_RUNS_AT_ONCE = 5


def max_runs_at_once() -> int:
    """MAX_RUNS_AT_ONCE from the environment (1 to 50), else the default."""
    load_dotenv()
    try:
        configured = int(os.environ.get("MAX_RUNS_AT_ONCE", ""))
    except ValueError:
        return MAX_RUNS_AT_ONCE
    return min(max(configured, 1), 50)


class RunSlots:
    """Who has a prep sheet being built: one run per person (an account across all its
    devices and tabs, a guest by network), so a double click can't spend twice,
    and at most MAX_RUNS_AT_ONCE for everyone. Regression (attack
    test, 2026-10-23): one app-wide lock let a single visitor's run block everyone."""

    def __init__(self, size: int | None = None):
        self.size = size or max_runs_at_once()
        self.running: set[str] = set()
        self.finishing = itertools.count()
        self.lock = threading.Lock()

    def take(self, key: str) -> str | None:
        """Take a slot for this person, or say why not."""
        with self.lock:
            if key in self.running:
                return BUSY
            if len(self.running) >= self.size:
                return FULL
            self.running.add(key)
            return None

    def to_background(self, key: str) -> str:
        """The person's result is shown, so they may start another run, but this one still
        counts towards MAX_RUNS_AT_ONCE while it finishes. Returns what to give back then.
        Regression (sweep, 2026-11-06): for up to 48 s after a brief appeared, the hidden
        review (removed 2026-11-19) made the next one answer "Your other search is still
        running"."""
        finishing = f"{key} finishing {next(self.finishing)}"
        with self.lock:
            self.running.discard(key)
            self.running.add(finishing)
        return finishing

    def give_back(self, key: str) -> None:
        with self.lock:
            self.running.discard(key)

    def busy(self) -> bool:
        return bool(self.running)


class ReadPostings:
    """Postings read a moment ago, each under a random token given to the page. Building
    the pack names the token, so the pack's job fields are the ones the server read, never
    ones a page sends back; and only the person who read a posting can use it."""

    def __init__(self, most: int = 500, seconds: float = 3600, clock=time.monotonic):
        self.most, self.seconds, self.clock = most, seconds, clock
        self.kept: dict[str, tuple[float, str, Posting]] = {}
        self.lock = threading.Lock()

    def keep(self, posting: Posting, owner: str) -> str:
        token = secrets.token_urlsafe(16)
        with self.lock:
            now = self.clock()
            for old in [t for t, (at, _, _) in self.kept.items() if now - at >= self.seconds]:
                del self.kept[old]
            while len(self.kept) >= self.most:
                del self.kept[next(iter(self.kept))]
            self.kept[token] = (now, owner, posting)
        return token

    def get(self, token: str, owner: str) -> Posting | None:
        with self.lock:
            kept = self.kept.get(token)
        if kept is None or kept[1] != owner or self.clock() - kept[0] >= self.seconds:
            return None
        return kept[2]


class GuestSheets:
    """A guest's new prep sheets, each held for a few minutes under a random token sent with
    it, never in the database. Someone who signs in while their sheet is being built gets it
    saved to the account with that token (POST /api/prep-packs/claim): the run began as a
    guest's, so the server didn't save it, and the page keeps sheets in the browser only for
    guests. Such a sheet was saved nowhere until 2026-11-30. The page claims a sheet the
    moment it arrives, so a few minutes is plenty."""

    def __init__(self, most: int = 100, seconds: float = 600, clock=time.monotonic):
        self.most, self.seconds, self.clock = most, seconds, clock
        self.kept: dict[str, tuple[float, str, dict]] = {}
        self.lock = threading.Lock()

    def keep(self, job: str, pack: dict) -> str:
        """Holds `pack` for the job keyed `job` (accounts/prep_packs.py); returns its token."""
        token = secrets.token_urlsafe(16)
        with self.lock:
            now = self.clock()
            for old in [t for t, (at, _, _) in self.kept.items() if now - at >= self.seconds]:
                del self.kept[old]
            while len(self.kept) >= self.most:
                del self.kept[next(iter(self.kept))]
            self.kept[token] = (now, job, pack)
        return token

    def get(self, token: str) -> tuple[str, dict] | None:
        """(the job's key, the sheet), while it's held."""
        with self.lock:
            kept = self.kept.get(token)
        if kept is None or self.clock() - kept[0] >= self.seconds:
            return None
        return kept[1], kept[2]

    def forget(self, token: str) -> None:
        with self.lock:
            self.kept.pop(token, None)


PACK_FAILED = (
    "The company was researched, but the prep sheet couldn't be put together. Please try again."
)


# Plain-English progress, by run-log step name. Steps not listed are never shown.
STAGES = {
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
    "P2 talking_points": "Writing talking points and questions",
    "P3 check_talk": "Checking them against the sheet's facts",
    "P5a find_company_pages": "Reading the company's own pages",
    "P5b pick_values_and_steps": "Finding its values and interview steps",
}


# How many of those steps a run will show, for "Step 5 of 13". Updating a brief skips its
# overview and people analysts; a prep pack adds its own steps (P…) to the brief's.
PACK_STEPS = sum(name.startswith("P") for name in STAGES)
BRIEF_STEPS = sum(not name.startswith("P") for name in STAGES)
UPDATE_STEPS = BRIEF_STEPS - 2


def stage_label(step_name: str) -> str | None:
    """'3 search (people)' -> 'Searching the web'; None for steps users don't see."""
    if step_name in STAGES:
        return STAGES[step_name]
    return next((label for name, label in STAGES.items() if step_name.startswith(name)), None)


# ----- Running a graph and streaming its progress -----

MakeServices = Callable[[str, Budget | None, RunLog], Services]


class Refused(Exception):
    """A request that can't go on (sign-in needed, too many requests, no uses left): create_app
    answers it with {"error": message} and the status code."""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def sse(kind: str, data: dict[str, Any]) -> str:
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n"


def friendly_error(error: Exception) -> str:
    if isinstance(error, MissingKeyError):
        return f"The app isn't set up yet: {error}"
    if isinstance(error, BudgetExceeded):
        return f"This search hit its free-tier limit ({error}). Try again later."
    if isinstance(error, InvalidInput | Refused):
        return str(error)
    return "Something went wrong while searching. Please try again in a minute."


def begin_run(slots: RunSlots, key: str, may_start: Callable[[], None]) -> None:
    """Take a run slot, or raise Refused saying why the run can't start (slot given back).
    `may_start` raises Refused when the person has no use left; it records nothing: the
    run records its use itself once the company's website is confirmed (research_work)."""
    if refusal := slots.take(key):
        raise Refused(refusal, 429)
    try:
        may_start()
    except Refused:
        slots.give_back(key)
        raise


def stream_run(
    slots: RunSlots,
    key: str,
    make_services: MakeServices,
    label: str,
    budget: Budget | None,
    work: Callable[[Services, Callable[[str, dict], None]], None],
    may_start: Callable[[], None],
) -> Response:
    """Run `work` in the background and stream its events; one run per person, and only
    within the usage limits. `may_start` raises Refused when the person can't start now."""
    begin_run(slots, key, may_start)
    events: queue.Queue[tuple[str, dict]] = queue.Queue()
    held = key

    def emit(kind: str, data: dict) -> None:
        nonlocal held
        if kind == "finished":  # before the page hears, so it can start another at once
            held = slots.to_background(key)
        events.put((kind, data))

    def watch(phase: str, step: StepRecord) -> None:
        if stage := stage_label(step.name):
            emit("step", {"phase": phase, "stage": stage, "failed": bool(step.error)})

    def worker() -> None:
        try:
            log = RunLog(label, echo=lambda _: None, watch=watch)
            work(make_services(label, budget, log), emit)
        except Exception as error:
            problem = {"message": friendly_error(error)}
            if isinstance(error, WrongWebsite):
                problem["field"] = "website"  # the page opens the website box to fix it
            emit("error", problem)
        finally:
            slots.give_back(held)
            emit("done", {})

    threading.Thread(target=worker, daemon=True).start()

    def stream() -> Iterator[str]:
        while True:
            kind, data = events.get()
            yield sse("done" if kind == "finished" else kind, data)
            if kind in ("done", "finished"):
                return

    return StreamingResponse(stream(), media_type="text/event-stream")


def reuse_shared_links(start: ResearchState, shared: LinkStore, services: Services) -> None:
    """Start with the company's saved links if a brief cited them in the last month."""
    with services.log.step("shared links", start["company"]) as step:
        try:
            links = fresh_links(shared, start["company"], start["website"], datetime.now(UTC))
            start["shared_links"] = links
            step.output = f"{len(links)} saved links under a month old"
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"


def save_shared_links(state: ResearchState, shared: LinkStore, services: Services) -> None:
    """Save the links this brief cited for everyone's next brief on the company."""
    with services.log.step("save shared links", state["company"]) as step:
        try:
            links = useful_links(state)
            if links:
                shared.save(state["company"], state["website"], links)
            step.output = f"{len(links)} links saved"
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"


def check_unless_listed(
    start: ResearchState, services: Services, known: KnownWebsites | None
) -> None:
    """Well-known companies' sites skip the check that a site mentions the company, and
    a name typed in other capitals takes the list's ("meta" -> "Meta")."""
    listed = known.listed(start["company"], start["website"]) if known else None
    if listed is None:
        check_website_belongs(start, services)
    elif same_letters(listed, start["company"]):
        start["company"] = listed


def nothing() -> None:
    """The default for a hook that has nothing to do."""


def start_research(
    start: ResearchState,
    services: Services,
    known: KnownWebsites | None,
    record_use: Callable[[], None],
    wrong_website: Callable[[], None],
) -> None:
    """Check the company's website, and only then record the run's use. A website that
    isn't the company's raises WrongWebsite after `wrong_website` charges for it: the use
    used to be spent before the check even ran (audit, 2026-11-20)."""
    try:
        check_unless_listed(start, services, known)
    except WrongWebsite:
        wrong_website()
        raise
    record_use()


def research_work(
    start: ResearchState,
    save: Callable[[dict], None] | None = None,
    shared: LinkStore | None = None,
    known: KnownWebsites | None = None,
    record_use: Callable[[], None] = nothing,
    wrong_website: Callable[[], None] = nothing,
) -> Callable:
    """The company's brief, which a prep pack is cut from (prep_work). `save` keeps a
    finished brief for a signed-in account, so a pack for the same company soon after
    reuses it; a failed save is logged and never stops the run. `shared` holds everyone's
    useful links (research/shared_links.py): reused when under a month old, replaced by
    this brief's otherwise; failures there only cost credits. `record_use` and
    `wrong_website`: see start_research."""

    def work(services: Services, emit: Callable[[str, dict], None]) -> None:
        start_research(start, services, known, record_use, wrong_website)
        emit("plan", {"steps": UPDATE_STEPS if start.get("previous") else BRIEF_STEPS})
        if shared and not start.get("previous"):  # an update reuses even more
            reuse_shared_links(start, shared, services)
        state: ResearchState = start
        sent = False
        for update in build_research_graph().stream(start, context=services, stream_mode="values"):
            state = cast(ResearchState, update)
            # Show the brief as soon as it exists.
            if not sent and state.get("markdown") and (problem := brief_problem(state)):
                emit("error", {"message": problem})
                emit("finished", {})
                sent = True
            elif not sent and state.get("markdown"):
                contents = {source.url: source.content for source in all_sources(state)}
                brief = {
                    "company": state["company"],
                    "markdown": state["markdown"],
                    **brief_html(state["markdown"], contents),
                }
                if record := start.get("previous"):
                    brief["update"] = {"since": record["researched_at"]}
                if shared and not start.get("previous") and not start.get("shared_links"):
                    save_shared_links(state, shared, services)
                if save:
                    with services.log.step("save to account", state["company"]) as step:
                        try:
                            # The page never needs the research record; only later runs do.
                            save(brief | {"research": research_record(state)})
                            step.output = "saved"
                        except Exception as error:
                            step.error = f"{type(error).__name__}: {error}"
                emit("brief", brief)
                emit("finished", {})
                sent = True
        if not sent:
            emit("error", {"message": "The brief couldn't be written. Please try again."})
        save_research_run(state, services)

    return work


def pack_for_page(
    posting: Posting,
    brief: dict,
    pages: CompanyPages,
    services: Services,
    notes: list[str],
) -> tuple[dict, Pack]:
    """The pack for a posting from the company's brief as sent to the page (or saved), and
    the pack itself (for the dashboard's summary). The company's own pages come in read:
    the questions they may ask draw on its values."""
    pack = build_pack(posting, brief["markdown"], services.llm, services.log, notes, pages=pages)
    view = {
        "company": pack.company,
        "role": pack.posting.role,
        "title": pack.title,
        "posting": posting_view(pack.posting),
        **pack_html(pack, brief),
        "practice": practice_view(pack),
    }
    return view, pack


def practice_view(pack: Pack) -> dict:
    """What the page's practice interview sends with each answer: the questions they may
    ask, the posting's own lines and the company's values (prep/practice.py)."""
    return {
        "questions": [line.text for line in pack.talk.likely_questions],
        "posting_lines": [line.text for line in job_lines(pack.posting)],
        "values": [line.text for line in pack.values],
        # "Why do you want to work here?" is judged against these (2026-11-19).
        "company_facts": [
            line.plain for line in (*pack.does, *pack.money, *pack.news, *pack.values)
        ][:MAX_COMPANY_FACTS],
    }


def save_sheet_summary(
    pack: Pack, kind: str, found_by: str, services: Services, stats: RunStatsStore | None
) -> None:
    """The sheet's summary for the dashboard (research/run_stats.py). Bookkeeping: the
    sheet is already shown, so a failure is only logged."""
    if stats is None:
        return
    try:
        stats.add(sheet_summary(services.log.as_dict(services.budget), pack, found_by, kind))
    except Exception as error:
        services.log.echo(f"sheet summary not saved: {type(error).__name__}: {error}")


def update_notes(brief: dict) -> list[str]:
    """The sheet's note when its brief updated an earlier one (research/update.py)."""
    if update := brief.get("update"):
        since = str(update.get("since", ""))[:10]
        return [
            f"The company facts were updated from your research of {since}: new results, "
            "news and deals only."
        ]
    return []


class PagesReader:
    """The company's own pages (prep/company_pages.py), read while the company is
    researched rather than after it: a sheet waited for both in turn (round check,
    2026-11-19). Started only once the website has been checked, so a wrong website
    spends nothing."""

    def __init__(self, company: str, website: str, services: Services):
        self.company, self.website, self.services = company, website, services
        self.pool = ThreadPoolExecutor(1)
        self.reading: Future[CompanyPages] | None = None

    def __enter__(self) -> "PagesReader":
        return self

    def __exit__(self, *_) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    def start(self) -> None:
        if self.reading is None:
            self.reading = self.pool.submit(
                company_pages, self.company, self.website, self.services
            )

    def result(self) -> CompanyPages:
        if self.reading is None:
            self.start()
        return self.reading.result() if self.reading else CompanyPages()


def prep_work(
    posting: Posting,
    website: str,
    research: Callable | None,
    recent: tuple[dict, datetime] | None,
    save: Callable[[dict], dict] | None,
    stats: RunStatsStore | None = None,
    found_by: str = "typed",
    record_use: Callable[[], None] = nothing,
) -> Callable:
    """A prep pack: the company's brief (research/graph.py), then the pack cut from it.
    `research` is a brief's own work (research_work), whose brief is turned into the pack
    instead of being shown; it records the run's use itself. Or `recent` is the account's
    brief on the company from the last day, nothing is researched, and `record_use`
    records the use first. `save`
    keeps the pack and returns what the page needs to find it: its id, for a signed-in
    account, or a guest's token to claim it with (GuestSheets); a failed save is
    logged and never stops the pack. `stats` keeps the sheet's summary for the dashboard,
    with `found_by` saying how the company's website was found."""

    def work(services: Services, emit: Callable[[str, dict], None]) -> None:
        with PagesReader(posting.company, website, services) as pages:
            run(services, emit, pages)

    def run(services: Services, emit: Callable[[str, dict], None], pages: "PagesReader") -> None:
        def send_pack(brief: dict, notes: list[str], kind: str) -> None:
            try:
                pack, made = pack_for_page(posting, brief, pages.result(), services, notes)
            except Exception as error:
                services.log.echo(f"pack not made: {type(error).__name__}: {error}")
                emit("error", {"message": PACK_FAILED})
                return
            if save:
                with services.log.step("save pack", pack["title"]) as step:
                    try:
                        kept = save(pack)
                        pack |= kept
                        step.output = "held for sign-in" if "claim" in kept else "saved"
                    except Exception as error:
                        step.error = f"{type(error).__name__}: {error}"
            emit("pack", pack)
            save_sheet_summary(made, kind, found_by, services, stats)

        if recent:
            record_use()
            brief, saved_at = recent
            emit("plan", {"steps": PACK_STEPS})
            pages.start()
            send_pack(
                brief,
                [
                    f"The company facts are from your brief of {saved_at:%Y-%m-%d}, under a "
                    "day old. No new research was needed."
                ],
                "reused",
            )
            emit("finished", {})
            with contextlib.suppress(Exception):  # bookkeeping; the pack is already shown
                services.log.save(services.budget, {})
            return

        def relay(kind: str, data: dict) -> None:
            """The brief's own events, with its brief turned into the pack."""
            if kind == "plan":
                emit("plan", {"steps": data["steps"] + PACK_STEPS})
                pages.start()  # the website is checked by now, so the searches may run
            elif kind == "brief":
                send_pack(data, update_notes(data), "update" if data.get("update") else "new")
            else:
                emit(kind, data)

        if research is None:
            raise RuntimeError("a prep pack needs research or a recent brief")
        research(services, relay)

    return work
