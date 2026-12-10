"""Running a prep sheet: one run per person, its progress streamed to the page.

The run streams Server-Sent Events to the page: "run" (its token, RunResults), "plan" (the
steps to come), "step" (progress in plain English), then "pack" (the result), "error", and
finally "done".
Each person has one run at a time, and at most MAX_RUNS_AT_ONCE run in all (RunSlots), so
a second click can't spend the free credits twice. A posting read a moment ago
(ReadPostings) and a guest's new sheet (GuestSheets) are each kept a while under a random
token.
"""

import contextlib
import json
import queue
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, tzinfo
from typing import Any, cast

from fastapi.responses import Response, StreamingResponse

from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import ResearchState
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.core.steps import (
    SAVE_PACK,
    SAVE_SHARED_LINKS,
    SAVE_TO_ACCOUNT,
    SHARED_LINKS,
    STEPS,
    is_sheet_step,
    step_named,
)
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.messages import BUSY, BUSY_ON_NETWORK, FULL, NOT_SET_UP, RUN_FAILED, SEARCH_LIMIT
from firmfinds.prep.company_pages import CompanyPages, company_pages
from firmfinds.prep.pack import Pack, build_pack, job_lines
from firmfinds.prep.posting import Posting, posting_view
from firmfinds.prep.practice import MAX_COMPANY_FACTS
from firmfinds.research.graph import (
    InvalidInput,
    WrongWebsite,
    all_sources,
    brief_problem,
    build_research_graph,
    check_website_belongs,
)
from firmfinds.research.history import research_record
from firmfinds.research.naming import same_letters
from firmfinds.research.run_stats import RunStatsStore, sheet_summary
from firmfinds.research.shared_links import LinkStore, fresh_links, useful_links
from firmfinds.services import MissingKeyError, Services
from firmfinds.web.sheet_html import brief_html, pack_html

# Runs mostly wait on Tavily and the AI, so several at once are light for the server; what
# they may spend is limited by the uses (accounts/usage.py). Measured with
# evals/parallel.py: 5 real briefs at once took 81 s in all (one alone takes 65-95 s) and
# raised memory from 209 to 286 MB (Render free: 512).
MAX_RUNS_AT_ONCE = 5


class RunSlots:
    """Who has a prep sheet being built: one run per person (an account across all its
    devices and tabs, a guest by network), so a double click can't spend twice,
    and at most MAX_RUNS_AT_ONCE for everyone. Regression: one app-wide lock let a
    single visitor's run block everyone."""

    def __init__(self):
        self.size = MAX_RUNS_AT_ONCE  # evals/parallel.py raises it
        self.running: set[str] = set()
        self.lock = threading.Lock()

    def take(self, key: str) -> str | None:
        """Take a slot for this person, or say why not."""
        with self.lock:
            if key in self.running:
                return BUSY_ON_NETWORK if key.startswith("guest:") else BUSY
            if len(self.running) >= self.size:
                return FULL
            self.running.add(key)
            return None

    def give_back(self, key: str) -> None:
        with self.lock:
            self.running.discard(key)


class Held[T]:
    """Values held a while in the server's memory, each under a random token: for
    `seconds`, at most `most` at once, the oldest let go first, so requests can't grow it
    without end."""

    def __init__(self, most: int, seconds: float, clock: Callable[[], float] = time.monotonic):
        self.most, self.seconds, self.clock = most, seconds, clock
        self.kept: dict[str, tuple[float, T]] = {}
        self.lock = threading.Lock()

    def hold(self, value: T) -> str:
        """Holds `value`; returns its token."""
        token = secrets.token_urlsafe(16)
        with self.lock:
            now = self.clock()
            for old in [t for t, (at, _) in self.kept.items() if now - at >= self.seconds]:
                del self.kept[old]
            while len(self.kept) >= self.most:
                del self.kept[next(iter(self.kept))]
            self.kept[token] = (now, value)
        return token

    def held(self, token: str) -> T | None:
        """The value under `token`, while it's held."""
        with self.lock:
            kept = self.kept.get(token)
        if kept is None or self.clock() - kept[0] >= self.seconds:
            return None
        return kept[1]

    def forget(self, token: str) -> None:
        with self.lock:
            self.kept.pop(token, None)


class ReadPostings(Held[tuple[str, Posting]]):
    """Postings read a moment ago, each under a random token given to the page. Building
    the pack names the token, so the pack's job fields are the ones the server read, never
    ones a page sends back; and only the person who read a posting can use it."""

    def __init__(self, most: int = 500, seconds: float = 3600, clock=time.monotonic):
        super().__init__(most, seconds, clock)

    def keep(self, posting: Posting, owner: str) -> str:
        return self.hold((owner, posting))

    def get(self, token: str, owner: str) -> Posting | None:
        held = self.held(token)
        if held is None or held[0] != owner:
            return None
        return held[1]


class GuestSheets(Held[tuple[str, dict]]):
    """A guest's new prep sheets, each held for a few minutes under a random token sent with
    it, never in the database. Someone who signs in while their sheet is being built gets it
    saved to the account with that token (POST /api/prep-packs/claim): the run began as a
    guest's, so the server didn't save it, and the page keeps sheets in the browser only for
    guests. The page claims a sheet the moment it arrives, so a few minutes is plenty."""

    def __init__(self, most: int = 100, seconds: float = 600, clock=time.monotonic):
        super().__init__(most, seconds, clock)

    def keep(self, job: str, pack: dict) -> str:
        """Holds `pack` for the job keyed `job` (accounts/prep_packs.py); returns its token."""
        return self.hold((job, pack))

    def get(self, token: str) -> tuple[str, dict] | None:
        """(the job's key, the sheet), while it's held."""
        return self.held(token)


class RunResults(Held[dict]):
    """Each run's progress ("plan" and "step" events, each with when it happened) and what
    it ended with ({"pack": …} or {"error": …}), held under a random token the page gets
    first, before anything is spent. A page that lost the stream (reloaded, left and came
    back, a phone that slept) asks with the token (GET /api/prep/run/…): it shows the steps
    it missed and then the sheet, instead of building again and spending another use. The
    token alone opens it: a guest's network address, which counts their uses, changes when a
    phone moves from Wi-Fi to mobile data. Held 10 minutes after the run ends."""

    def __init__(self, most: int = 50, seconds: float = 600, clock=time.monotonic):
        super().__init__(most, seconds, clock)

    def start(self) -> str:
        return self.hold({"events": [], "outcome": None, "began": self.clock()})

    def note(self, token: str, kind: str, data: dict) -> None:
        """A progress event, with when it happened."""
        with self.lock:
            if kept := self.kept.get(token):
                kept[1]["events"].append((kind, data, self.clock()))

    def finish(self, token: str, outcome: dict) -> None:
        """The run's sheet or error, with how many seconds the run took, held for 10 minutes
        from now. A page that hears it late shows that time, not the time it was away."""
        with self.lock:
            if kept := self.kept.get(token):
                now = self.clock()
                took = {"seconds": now - kept[1]["began"]}
                self.kept[token] = (now, kept[1] | {"outcome": outcome | took})

    def progress(self, token: str) -> tuple[list[dict], dict | None] | None:
        """(the progress events so far, each with how many seconds ago it happened; the
        outcome with how many seconds the run took, or None while it runs), or None once the
        run isn't held."""
        held = self.held(token)
        if held is None:
            return None
        with self.lock:
            now = self.clock()
            events = [
                {"kind": kind, "data": data, "ago": now - at} for kind, data, at in held["events"]
            ]
            return events, held["outcome"]


# How many steps with a progress line (core/steps.py) a run will show, for "Step 5 of 13".
# Updating a brief skips its overview and people analysts; a prep pack adds its own steps
# (P…) to the brief's.
PACK_STEPS = sum(1 for step in STEPS if step.stage and is_sheet_step(step.name))
BRIEF_STEPS = sum(1 for step in STEPS if step.stage and not is_sheet_step(step.name))
UPDATE_STEPS = BRIEF_STEPS - 2


def stage_label(step_name: str) -> str | None:
    """'3 search (people)' -> 'Searching the web'; None for steps users don't see."""
    step = step_named(step_name)
    return step.stage if step else None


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
        return NOT_SET_UP.format(problem=error)
    if isinstance(error, BudgetExceeded):
        return SEARCH_LIMIT.format(problem=error)
    if isinstance(error, InvalidInput | Refused):
        return str(error)
    return RUN_FAILED


def begin_run(slots: RunSlots, key: str, may_start: Callable[[], None]) -> None:
    """Take a run slot, or raise Refused saying why the run can't start (slot given back).
    `may_start` raises Refused when the person has no use left; it records nothing: the
    run records its use itself once the company's website is confirmed (prep_work)."""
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
    work: Callable[[Services, Callable[[str, dict], None]], None],
    may_start: Callable[[], None],
    results: RunResults,
) -> Response:
    """Run `work` in the background and stream its events; one run per person, and only
    within the usage limits. `may_start` raises Refused when the person can't start now.
    Its sheet or error is also held in `results`, for a page that lost the stream."""
    begin_run(slots, key, may_start)
    events: queue.Queue[tuple[str, dict]] = queue.Queue()
    token = results.start()
    events.put(("run", {"token": token}))

    def emit(kind: str, data: dict) -> None:
        if kind in ("pack", "error"):
            results.finish(token, {kind: data})
        elif kind in ("plan", "step"):
            results.note(token, kind, data)
        events.put((kind, data))

    def watch(phase: str, step: StepRecord) -> None:
        if stage := stage_label(step.name):
            emit("step", {"phase": phase, "stage": stage, "failed": bool(step.error)})

    def worker() -> None:
        try:
            log = RunLog(watch=watch)
            work(make_services(label, None, log), emit)
        except Exception as error:
            problem = {"message": friendly_error(error)}
            if isinstance(error, WrongWebsite):
                problem["field"] = "website"  # the page opens the website box to fix it
            emit("error", problem)
        finally:
            slots.give_back(key)
            emit("done", {})

    threading.Thread(target=worker, daemon=True).start()

    def stream() -> Iterator[str]:
        while True:
            kind, data = events.get()
            yield sse(kind, data)
            if kind == "done":
                return

    return StreamingResponse(stream(), media_type="text/event-stream")


def reuse_shared_links(start: ResearchState, shared: LinkStore, services: Services) -> None:
    """Start with the company's saved links if a brief cited them in the last month."""
    with services.log.step(SHARED_LINKS.name) as step:
        try:
            start["shared_links"] = fresh_links(
                shared, start["company"], start["website"], datetime.now(UTC)
            )
        except Exception as error:
            step.error = f"{type(error).__name__}: {error}"


def save_shared_links(state: ResearchState, shared: LinkStore, services: Services) -> None:
    """Save the links this brief cited for everyone's next brief on the company."""
    with services.log.step(SAVE_SHARED_LINKS.name) as step:
        try:
            links = useful_links(state)
            if links:
                shared.save(state["company"], state["website"], links)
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


def start_research(
    start: ResearchState,
    services: Services,
    known: KnownWebsites | None,
    record_use: Callable[[], None],
    wrong_website: Callable[[], None],
) -> None:
    """Check the company's website, and only then record the run's use. A website that
    isn't the company's raises WrongWebsite after `wrong_website` charges for it: recording
    the use first would spend it before the check even ran."""
    try:
        check_unless_listed(start, services, known)
    except WrongWebsite:
        wrong_website()
        raise
    record_use()


def finished_brief(
    state: ResearchState,
    services: Services,
    shared: LinkStore,
    save: Callable[[dict], None] | None,
) -> dict:
    """The new brief a pack is cut from. One made from fresh searches saves its cited
    links for everyone's next brief on the company; a signed-in account keeps the brief."""
    contents = {source.url: source.content for source in all_sources(state)}
    brief = {
        "company": state["company"],
        "markdown": state["markdown"],
        **brief_html(state["markdown"], contents),
    }
    if record := state.get("previous"):
        brief["update"] = {"since": record["researched_at"]}
    if not state.get("previous") and not state.get("shared_links"):
        save_shared_links(state, shared, services)
    if save:
        with services.log.step(SAVE_TO_ACCOUNT.name) as step:
            try:
                # The page never needs the research record; only later runs do.
                save(brief | {"research": research_record(state)})
            except Exception as error:
                step.error = f"{type(error).__name__}: {error}"
    return brief


def pack_for_page(
    posting: Posting,
    brief: dict,
    pages: CompanyPages,
    services: Services,
    notes: list[str],
    zone: tzinfo = UTC,
) -> tuple[dict, Pack]:
    """The pack for a posting from the company's brief as sent to the page (or saved), and
    the pack itself (for the dashboard's summary). The company's own pages come in read:
    the questions they may ask draw on its values. The sheet is dated in the visitor's
    time `zone`."""
    pack = build_pack(
        posting,
        brief["markdown"],
        services.llm,
        services.log,
        notes,
        now=datetime.now(zone),
        pages=pages,
    )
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
        # "Why do you want to work here?" is judged against these.
        "company_facts": [
            line.plain for line in (*pack.does, *pack.money, *pack.news, *pack.values)
        ][:MAX_COMPANY_FACTS],
    }


def save_sheet_summary(
    pack: Pack, kind: str, found_by: str, services: Services, stats: RunStatsStore
) -> None:
    """The sheet's summary for the dashboard (research/run_stats.py)."""
    with contextlib.suppress(Exception):  # bookkeeping; the sheet is already shown
        stats.add(sheet_summary(services.log.as_dict(services.budget), pack, found_by, kind))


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
    researched rather than after it, so a sheet doesn't wait for both in turn. Started only
    once the website has been checked, so a wrong website spends nothing."""

    def __init__(self, company: str, website: str, services: Services):
        self.company, self.website, self.services = company, website, services
        self.pool = ThreadPoolExecutor(1)
        self.reading: Future[CompanyPages] | None = None

    def __enter__(self) -> "PagesReader":
        return self

    def __exit__(self, *_) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    def start(self) -> Future[CompanyPages]:
        if self.reading is None:
            self.reading = self.pool.submit(
                company_pages, self.company, self.website, self.services
            )
        return self.reading

    def result(self) -> CompanyPages:
        return self.start().result()


def prep_work(
    posting: Posting,
    start: ResearchState,
    recent: tuple[dict, datetime] | None,
    save: Callable[[dict], dict] | None,
    stats: RunStatsStore,
    found_by: str,
    record_use: Callable[[], None],
    save_brief: Callable[[dict], None] | None,
    shared: LinkStore,
    known: KnownWebsites | None,
    wrong_website: Callable[[], None],
    zone: tzinfo = UTC,
) -> Callable:
    """A prep pack: the company's brief (research/graph.py), then the pack cut from it.

    If `recent` is the account's brief on the company from the last day, nothing is
    researched, and `record_use` records the use first. Otherwise the brief is researched
    (an update of the last one when `start` has it), and the use is recorded once the
    company's website is checked (`known` and `wrong_website`: see start_research).
    `save_brief` keeps the new brief for a signed-in account, so a pack for the same
    company soon after reuses it. `shared` holds everyone's useful links
    (research/shared_links.py): reused when under a month old, replaced by this brief's
    otherwise; failures there only cost credits.

    `save` keeps the pack and returns what the page needs to find it: its id, for a
    signed-in account, or a guest's token to claim it with (GuestSheets). A failed save,
    of the brief or the pack, is recorded as its step's error and never stops the pack.
    `stats` keeps the sheet's summary for the dashboard, with `found_by` saying how the
    company's website was found. `zone` is the visitor's time zone, which dates the sheet."""

    def work(services: Services, emit: Callable[[str, dict], None]) -> None:
        with PagesReader(posting.company, start["website"], services) as pages:
            run(services, emit, pages)

    def run(services: Services, emit: Callable[[str, dict], None], pages: "PagesReader") -> None:
        def send_pack(brief: dict, notes: list[str], kind: str) -> None:
            try:
                pack, made = pack_for_page(posting, brief, pages.result(), services, notes, zone)
            except Exception:
                emit("error", {"message": RUN_FAILED})
                return
            if save:
                with services.log.step(SAVE_PACK.name) as step:
                    try:
                        pack |= save(pack)
                    except Exception as error:
                        step.error = f"{type(error).__name__}: {error}"
            emit("pack", pack)
            save_sheet_summary(made, kind, found_by, services, stats)

        if recent:
            record_use()
            brief, saved_at = recent
            saved_on = saved_at.astimezone(zone)
            emit("plan", {"steps": PACK_STEPS})
            pages.start()
            send_pack(
                brief,
                [
                    f"The company facts are from your brief of {saved_on:%Y-%m-%d}, under a "
                    "day old. No new research was needed."
                ],
                "reused",
            )
            return

        start_research(start, services, known, record_use, wrong_website)
        steps = UPDATE_STEPS if start.get("previous") else BRIEF_STEPS
        emit("plan", {"steps": steps + PACK_STEPS})
        pages.start()  # the website is checked by now, so the searches may run
        if not start.get("previous"):  # an update reuses even more
            reuse_shared_links(start, shared, services)
        state = cast(ResearchState, build_research_graph().invoke(start, context=services))
        if problem := brief_problem(state):
            emit("error", {"message": problem})
            return
        brief = finished_brief(state, services, shared, save_brief)
        send_pack(brief, update_notes(brief), "update" if brief.get("update") else "new")

    return work
