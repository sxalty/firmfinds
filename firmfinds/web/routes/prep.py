"""Prep for a job (prep/): read the posting, then build its prep sheet ("pack" in the code)."""

import contextlib
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from functools import partial

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from firmfinds.accounts.prep_packs import job_key
from firmfinds.core.models import ResearchState
from firmfinds.core.run_log import RunLog
from firmfinds.core.steps import READ_POSTING
from firmfinds.core.urls import host_of
from firmfinds.discovery.lookup import lookup_budget
from firmfinds.messages import AI_PAUSED, NO_JOB_TITLE, POSTING_FAILED, READ_AGAIN, RUN_GONE
from firmfinds.prep.posting import (
    PostingClosed,
    PostingUnreadable,
    posting_view,
    read_posting,
)
from firmfinds.prep.posting import cleaned as check_posting_input
from firmfinds.research.graph import InvalidInput, research_input
from firmfinds.research.run_stats import refused_summary
from firmfinds.research.update import UPDATE_AFTER, can_update, same_website
from firmfinds.web.runs import prep_work, stream_run
from firmfinds.web.server import Server, ServerDep

router = APIRouter()


class PostingToRead(BaseModel):
    """What the page sends to Prep for a job: the job's link, or the whole posting pasted
    in. The page has one box and tells which it is (prep.js); prep/posting.py checks each."""

    link: str = ""
    text: str = ""


def account_history(
    server: Server, user_id: str | None, start: ResearchState
) -> tuple[Callable[[dict], None] | None, tuple[dict, datetime] | None]:
    """(how to save the brief, the account's last brief on this company) for a run; both
    None for a guest. Sets `start["previous"]` when the run should be an update: the last
    brief is at least a day old and its last full research under two weeks old."""
    if not user_id:
        return None, None
    briefs = server.briefs
    try:
        previous = briefs.latest(user_id, start["company"])
    except Exception:
        previous = None  # no comparison this time; the brief itself still runs
    record = previous[0].get("research") if previous else None
    if not same_website(record, start["website"]):
        previous = None  # maybe another company with this name: nothing to compare with
    if record and can_update(record, start["website"]):
        start["previous"] = record
    return (lambda brief: briefs.save(user_id, brief["company"], brief)), previous


def visitor_zone(utc_offset: str) -> tzinfo:
    """The visitor's time zone from the minutes ahead of UTC the page sends, so a sheet
    built in the evening isn't dated tomorrow (the server runs in UTC). Real offsets are
    UTC-12 to UTC+14; anything else is UTC."""
    try:
        minutes = int(utc_offset)
    except ValueError:
        return UTC
    return timezone(timedelta(minutes=minutes)) if -12 * 60 <= minutes <= 14 * 60 else UTC


def note_refused(server: Server, link: str, failed: bool = False) -> None:
    """A posting that couldn't be read, for the dashboard; never stops the answer."""
    with contextlib.suppress(Exception):
        server.run_stats.add(refused_summary(link, datetime.now(UTC), failed))


@router.post("/api/prep/posting")
def prep_posting(request: Request, sent: PostingToRead, server: ServerDep) -> Response:
    """A job posting's fixed fields, and a token to build its pack with. Quick, so it
    takes no run slot and no use; it counts as a website lookup (one small AI call)."""
    visitor = server.person(request)
    try:
        # Checked before the lookup is counted, so a typing mistake costs nothing.
        check_posting_input(sent.link, sent.text)
    except InvalidInput as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    server.use(visitor, "lookup")
    try:
        log = RunLog()
        services = server.make_services("posting", lookup_budget(), log)
        with services.log.step(READ_POSTING.name) as step:
            posting = read_posting(
                link=sent.link,
                text=sent.text,
                llm=services.llm,
                step=step,
                fetch=server.job_boards,
                get=server.job_pages,
            )
    except PostingClosed as error:
        return JSONResponse({"error": str(error)}, status_code=422)
    except PostingUnreadable as error:
        note_refused(server, sent.link)
        return JSONResponse({"error": str(error)}, status_code=422)
    except Exception:
        note_refused(server, sent.link, failed=True)
        return JSONResponse({"error": POSTING_FAILED}, status_code=503)
    if not posting.role:
        # A sheet with no job would spend a use and a run's searches on the company alone.
        return JSONResponse({"error": NO_JOB_TITLE}, status_code=422)
    return JSONResponse(
        {
            "posting": posting_view(posting),
            "token": server.postings.keep(posting, visitor.key),
            "website": posting.website or None,
        }
    )


@router.get("/api/prep/run/{token}")
def prep_run(token: str, server: ServerDep) -> Response:
    """A run's progress and outcome for a page that lost its stream (RunResults): 202 with
    the steps so far while it runs, then its sheet or error with them; 410 once it's no
    longer held."""
    progress = server.run_results.progress(token)
    if progress is None:
        return JSONResponse({"error": RUN_GONE}, status_code=410)
    events, outcome = progress
    if outcome is None:
        return JSONResponse({"events": events}, status_code=202)
    return JSONResponse(outcome | {"events": events})


@router.get("/api/prep")
def prep(
    request: Request,
    server: ServerDep,
    posting: str = "",
    company: str = "",
    website: str = "",
    found_by: str = "",
    utc_offset: str = "",
) -> Response:
    """A prep pack for a posting read a moment ago: one use, like a brief. The company
    is researched as a brief is (an update when that applies), unless the account's
    brief on it is under a day old: then the pack is cut from that, with no research.
    The use is recorded once the run has checked the company's website."""
    visitor = server.person(request)
    read = server.postings.get(posting, visitor.key)
    if read is None:
        return JSONResponse({"error": READ_AGAIN}, status_code=410)
    if server.ai_health.down():
        # Before any use or search: the searches run first and would be spent for nothing.
        return JSONResponse({"error": AI_PAUSED}, status_code=503)
    try:
        start = research_input(company or read.company, website)
    except InvalidInput as error:
        return JSONResponse({"error": str(error)}, status_code=400)
    user_id = visitor.user_id
    save_brief, previous = account_history(server, user_id, start)
    recent = None
    if previous and datetime.now(UTC) - previous[1] < UPDATE_AFTER:
        recent = previous
    job = replace(read, company=start["company"])
    key = job_key(job.link, job.company, job.role)
    known_websites = server.known_websites

    def save_pack(account_id: str, pack: dict) -> dict:
        pack_id = server.packs.save(account_id, key, pack)
        return {} if pack_id is None else {"id": pack_id}

    def hold_guest_pack(pack: dict) -> dict:
        """Held in case the guest signs in before it arrives (GuestSheets)."""
        return {"claim": server.guest_sheets.keep(key, dict(pack))}

    def record_use() -> None:
        server.use(visitor, "research")

    # How the website was found, for the dashboard: the server checks the posting and
    # the list itself; the page says whether its lookup searched, or it was typed.
    if read.website and host_of(read.website) == host_of(start["website"]):
        found_by = "posting"
    elif known_websites and known_websites.listed(start["company"], start["website"]):
        found_by = "list"
    return stream_run(
        server.runs,
        visitor.key,
        server.make_services,
        start["company"],
        prep_work(
            job,
            start,
            recent,
            partial(save_pack, user_id) if user_id else hold_guest_pack,
            server.run_stats,
            found_by,
            record_use=record_use,
            save_brief=save_brief,
            shared=server.shared_links,
            known=known_websites,
            wrong_website=partial(server.charge_wrong_website, visitor),
            zone=visitor_zone(utc_offset),
        ),
        partial(server.use, visitor, "research", record=False),
        server.run_results,
    )
