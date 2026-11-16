"""The web page: research a company or find companies, with live progress, or find jobs.

    uv run python -m firmfinds serve      then open http://127.0.0.1:8000

Each run streams Server-Sent Events to the page: "step" (progress in plain English),
then "brief" or "companies" (the result), "error", and finally "done". The research
stream ends as soon as the brief is sent; the internal review finishes in the
background. Each person has one run at a time until its result is shown, and at most
MAX_RUNS_AT_ONCE run in all (RunSlots), so a second click can't spend the free credits
twice. Job searches are a
few quick requests to free job sources and answer with plain JSON.
"""

import contextlib
import html
import ipaddress
import itertools
import json
import logging
import os
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache, partial
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, cast

import markdown
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from firmfinds.accounts.briefs import BriefStore, SavedBrief, briefs_for
from firmfinds.accounts.past_searches import (
    TOOLS,
    PastSearchStore,
    company_search,
    for_the_page,
    job_search,
    past_searches_for,
)
from firmfinds.accounts.saved_items import (
    COMPANIES,
    JOBS,
    BadSaved,
    SavedStore,
    clean_company,
    clean_job,
    saved_for,
)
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
from firmfinds.ask.answer import (
    MAX_QUESTION_CHARS,
    MIN_QUESTION_CHARS,
    answer_question,
    ask_budget,
    clean_question,
)
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import REVIEW_CRITERIA, ResearchState, WebsiteLookup
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.core.text import EMAIL_PATTERN
from firmfinds.core.urls import host_of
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
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.discovery.lookup import find_company_websites, lookup_budget
from firmfinds.jobs.careers_site import CHECK_UNAVAILABLE, JobsOnSite, jobs_on_company_site
from firmfinds.jobs.finder import clean_job_criteria, jobs_result
from firmfinds.jobs.sources import FindJobs, JobSearchUnavailable
from firmfinds.jobs.sources import find_jobs as find_jobs_online
from firmfinds.research.changes import changes_since
from firmfinds.research.checks import PRESS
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
from firmfinds.research.history import research_record
from firmfinds.research.naming import same_letters
from firmfinds.research.render import UNCONFIRMED_MARK
from firmfinds.research.reports import (
    BadReport,
    ReportStore,
    add_report,
    clean_report,
    reports_for,
)
from firmfinds.research.run_stats import (
    DAYS_SHOWN,
    RunStatsStore,
    dashboard_data,
    run_stats_for,
    run_summary,
)
from firmfinds.research.shared_links import LinkStore, fresh_links, links_for, useful_links
from firmfinds.research.update import can_update, same_website
from firmfinds.services import MissingKeyError, Services, discovery_budget, real_services

STATIC_DIR = Path(__file__).parent / "static"
BUSY = "Your other search is still running. Please wait for it to finish, then try again."
FULL = "FirmFinds is busy with other people's searches. Please try again in a minute."
# Runs mostly wait on Tavily and the AI, so several at once are light for the server; what
# they may spend is limited by the uses (accounts/usage.py). MAX_RUNS_AT_ONCE in .env
# changes it. Measured 2026-10-29 with evals/parallel.py: 5 real briefs at once took 81 s
# in all (one alone takes 65-95 s) and raised memory from 209 to 286 MB (Render free: 512).
MAX_RUNS_AT_ONCE = 5
# Questions are 3 quick AI calls, apart from briefs, so asking doesn't wait for a brief.
ASKS_AT_ONCE = 10


class JobToSave(BaseModel):
    title: str = ""
    company: str = ""
    location: str = ""
    url: str = ""
    card: dict[str, Any] = {}


class CompanyToSave(BaseModel):
    """A Find companies card as saved: what it showed, and the search that found it."""

    name: str = ""
    website: str = ""
    research_website: str = ""
    does: str = ""
    location: str = ""
    employees: str = ""
    search: str = ""
    card: dict[str, Any] = {}


class AccountDeletion(BaseModel):
    confirm: str = ""


class Question(BaseModel):
    """What the page sends to Ask your briefs. In the request's body, because an address
    is written to the server's logs (security cycle, 2026-11-09)."""

    question: str = ""


class ProblemReport(BaseModel):
    """What the page sends when a reader reports a problem with a line of a brief."""

    company: str = ""
    line: str = ""
    reason: str = ""
    note: str = ""


def admin_ids() -> set[str]:
    """Accounts that may see the dashboard: ADMIN_USER_IDS, comma-separated Supabase ids."""
    load_dotenv()
    return {id.strip() for id in os.environ.get("ADMIN_USER_IDS", "").split(",") if id.strip()}


def max_runs_at_once() -> int:
    """MAX_RUNS_AT_ONCE from the environment (1 to 50), else the default."""
    load_dotenv()
    try:
        configured = int(os.environ.get("MAX_RUNS_AT_ONCE", ""))
    except ValueError:
        return MAX_RUNS_AT_ONCE
    return min(max(configured, 1), 50)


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


class RunSlots:
    """Who has a brief or company search running: one run per person (an account across
    all its devices and tabs, a guest by network), so a double click can't spend twice,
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
        review made the next one answer "Your other search is still running"."""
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


SIGN_IN_FOR_BRIEFS = "Sign in to keep your briefs on any device."
BRIEF_NOT_FOUND = "That brief isn't saved anymore. It may have been removed on another device."
BRIEFS_UNAVAILABLE = "Couldn't reach your saved briefs right now. Please try again in a minute."
PAST_SEARCHES_UNAVAILABLE = (
    "Couldn't reach your past searches right now. Please try again in a minute."
)
PAST_SEARCH_GONE = "That search isn't saved anymore."
SAVED_JOBS_UNAVAILABLE = "Couldn't reach your saved jobs right now. Please try again in a minute."
CANT_SAVE = "That couldn't be saved. Please try again."
SAVED_COMPANIES_UNAVAILABLE = (
    "Couldn't reach your saved companies right now. Please try again in a minute."
)
SIGN_IN_TO_ASK = "Sign in to ask your briefs: they need briefs saved to your account."
BAD_QUESTION = f"Please ask a question of {MIN_QUESTION_CHARS} to {MAX_QUESTION_CHARS} characters."
ASKING = "Your other question is still being answered. Please wait for it, then ask again."
NO_BRIEFS_TO_ASK = (
    "You have no saved briefs to ask yet. Research a company while signed in: "
    "the brief is saved to your account, and then you can ask about it here."
)
SETTINGS_UNAVAILABLE = "Couldn't reach your settings right now. Please try again in a minute."
DELETE_CONFIRMATION = "delete my account"
TYPE_TO_DELETE = f'To delete your account, type "{DELETE_CONFIRMATION}".'
REPORT_UNAVAILABLE = "Couldn't send your report right now. Please try again in a minute."
TOO_MANY_REPORTS = (
    "FirmFinds can't take more reports right now. Please try again later, or email "
    "hello@firmfinds.com."
)
DASHBOARD_UNAVAILABLE = "Couldn't load the dashboard right now. Please try again in a minute."
ASK_FAILED = "Couldn't answer right now: the AI may be busy. Please try again in a minute."
JOBS_FAILED = "Couldn't search for jobs right now. Please try again in a minute."

USAGE_UNAVAILABLE = (
    "Couldn't check your remaining uses right now, so nothing was started. "
    "Please try again in a minute."
)

# Plain-English progress, by run-log step name. Steps not listed (the internal expert
# review) are never shown.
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


# How many of those steps a run will show, for "Step 5 of 13". A company search shares the
# brief's web search step; updating a brief skips its overview and people analysts.
BRIEF_STEPS = sum(not name.startswith("D") for name in STAGES)
UPDATE_STEPS = BRIEF_STEPS - 2
COMPANY_SEARCH_STEPS = sum(name.startswith("D") for name in STAGES) + 1


def stage_label(step_name: str) -> str | None:
    """'3 search (people)' -> 'Searching the web'; None for steps users don't see."""
    if step_name in STAGES:
        return STAGES[step_name]
    return next((label for name, label in STAGES.items() if step_name.startswith(name)), None)


# ----- Brief to HTML (the brief's text comes from web pages, so it is untrusted) -----

URL = re.compile(r"https://[^\s<>\"')\]]+")
CITATION = re.compile(r"\[(\d+)\]")
SOURCE_LINE = re.compile(r"^\[(\d+)\] (.*?) — (https://\S+)(.*?)\s*$")
# A phone number as the brief prints it: "+1 866 329 4466 (press 1 when it answers)".
PHONE = re.compile(
    r"(\+\d{1,3}(?: \d+)+)(" + re.escape(PRESS).replace(re.escape("{}"), r"(\d+)") + ")?"
)
# A short hotline as the brief shows it: "Hotline (Egypt): 19021",
# "Call center (Egypt): 16421".
HOTLINE = re.compile(r"((?:Hotline|Call cent(?:er|re)) \([^)]*\): )(\d{3,6})\b")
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
    "Analysis": "FirmFinds' reading of the cited facts, not an established fact.",
}
# The color of each label, by what it means: green confirmed, blue information, amber caution,
# red a problem, gray neutral, purple the AI's own view. Every label also says it in words, so
# color is never the only signal (WCAG 1.4.1; 2026-11-09).
TAG_TONES = {
    "Reported": "tone-confirmed",
    "Estimate": "tone-info",
    "Not found in sources": "tone-neutral",
    "⚠ Sources conflict": "tone-problem",
    "⚠ May be outdated": "tone-caution",
    "Analysis": "tone-ai",
}
ANALYSIS_LABEL = "What this means (analysis)"
# Skips whole tags first, so a note quoted inside a hover's attribute is left alone.
TAG_OR_OUTDATED_NOTE = re.compile(r"<[^>]+>|\((?:date not stated; )?may be outdated\)")
UNCONFIRMED_TIP = (
    "The fact-checker found the main point in the cited source, but not every detail (such "
    "as a date or figure). Check the source."
)


def link(url: str, text: str | None = None) -> str:
    url = url.rstrip(".,;:")
    return f'<a href="{url}" target="_blank" rel="noopener noreferrer">{text or url}</a>'


def outside_links(fragment: str, change: Callable[[str], str]) -> str:
    """`fragment` with `change` applied to its text; tags and the text of existing links
    are left alone, so a new link is never written inside an attribute or another link."""
    parts = re.split(r"(<[^>]+>)", fragment)
    in_link = False
    for index, part in enumerate(parts):
        if part.startswith("<"):
            in_link = bool(re.match(r"<a\b", part)) or (in_link and part != "</a>")
        elif part and not in_link:
            parts[index] = change(part)
    return "".join(parts)


def link_addresses(fragment: str) -> str:
    """Bare https:// addresses in the text become links. Regression (pentest, 2026-10-31):
    linking the whole HTML also rewrote addresses inside a Markdown link's href and title,
    so the inner link's quote ended the attribute and the rest of the address became an
    event handler."""
    return outside_links(fragment, lambda text: URL.sub(lambda m: link(m.group(0)), text))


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
            part = EMAIL_PATTERN.sub(lambda m: copyable(m.group()), part)
            part = HOTLINE.sub(lambda m: m.group(1) + copyable(m.group(2)), part)
            parts[index] = PHONE.sub(phone, part)
    return "".join(parts)


# ----- The last step: only what a brief is made of reaches the page -----

ANY_TEXT = re.compile(r".*", re.DOTALL)
CLASS_NAMES = re.compile(r"[a-z -]+")
SAFE_CLASSES = {
    "citation",
    "copy",
    "partly-mark",
    "phone-extension",
    "source-details",
    "source-number",
    "sources",
    "tag",
    *TAG_TONES.values(),
}
# Every tag brief_html writes, with the attributes it writes on that tag and what each may
# hold. A new tag, attribute, or class in a brief must be added here, or it is left out.
SAFE_TAGS: dict[str, dict[str, re.Pattern[str]]] = {
    "a": {
        "href": ANY_TEXT,  # written out only as https, else as "#"
        "target": re.compile("_blank"),
        "rel": re.compile("noopener noreferrer"),
        "class": CLASS_NAMES,
        "title": ANY_TEXT,
        "data-source": re.compile(r"\d+"),
        "data-quote": ANY_TEXT,
    },
    "button": {
        "type": re.compile("button"),
        "class": CLASS_NAMES,
        "data-copy": ANY_TEXT,
        "data-tip": ANY_TEXT,
    },
    "span": {"class": CLASS_NAMES, "tabindex": re.compile("0"), "data-tip": ANY_TEXT},
    "strong": {"class": CLASS_NAMES, "tabindex": re.compile("0"), "data-tip": ANY_TEXT},
    "li": {"id": re.compile(r"src-\d+")},
    "ol": {"class": CLASS_NAMES},
    **dict.fromkeys(("blockquote", "br", "code", "em", "h1", "h2", "h3", "h4", "h5", "h6"), {}),
    **dict.fromkeys(("hr", "p", "pre", "ul"), {}),
}
VOID_TAGS = {"br", "hr"}  # tags with no closing tag


class SafeHtml(HTMLParser):
    """Reads HTML and writes it out again from its parts, keeping only what a brief is made
    of: brief_html's own tags, their attributes with the kind of value it gives them, and
    text. Whatever else the HTML holds came from a web page or the AI and is left out."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rebuilt: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in SAFE_TAGS:
            self.rebuilt.append(f"<{tag}{self.attributes(tag, attrs)}>")

    def attributes(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        """The tag's attributes, written out again. Only an attribute's first value counts,
        as in a browser, and an address that isn't https becomes "#"."""
        seen: set[str] = set()
        written = ""
        for name, found in attrs:
            value = found or ""
            allowed = SAFE_TAGS[tag].get(name)
            first = name not in seen
            seen.add(name)
            if not first or not allowed or not allowed.fullmatch(value):
                continue
            if name == "class" and not set(value.split()) <= SAFE_CLASSES:
                continue
            if name == "href" and not value.startswith("https://"):
                value = "#"
            written += f' {name}="{html.escape(value)}"'
        return written

    def handle_endtag(self, tag: str) -> None:
        if tag in SAFE_TAGS and tag not in VOID_TAGS:
            self.rebuilt.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        self.rebuilt.append(html.escape(data, quote=False))


def only_safe_html(fragment: str) -> str:
    """The HTML rebuilt from its tags, attributes, and text, keeping only what a brief is
    made of (SAFE_TAGS) and only https links. The page puts a brief's HTML in as it is, so
    this is what stands between a web page's text and the reader's browser, whatever a
    step before it got wrong.

    Regression (security cycle, 2026-11-15): the last step used to be two replacements over
    the whole HTML, and one rewrote href="…" wherever it found it. A hover quote or a
    link's title ending in "href=" made it read on from that attribute's closing quotation
    mark to the next one in the text, and the words after it became attributes of the
    link: onmouseover reached the browser, where only the script policy stopped it. It was
    the third bug of this kind (2026-10-31, 2026-11-09), so nothing is patched in place
    any more: the HTML is read, and only what is allowed is written out again."""
    parser = SafeHtml()
    parser.feed(fragment)
    parser.close()
    return "".join(parser.rebuilt)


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
        """Source numbers in a line's text become citation links. Regression (security
        cycle, 2026-11-09): a number inside a link's address or title became one too, and
        its quotes ended that attribute early."""
        claim = html.unescape(TAG.sub("", match.group(2)))
        inner = outside_links(
            match.group(2),
            lambda text: CITATION.sub(lambda m: citation(m.group(1), claim), text),
        )
        return f"<{match.group(1)}>{inner}</{match.group(1)}>"

    body_html = markdown.markdown(html.escape(body, quote=False))
    body_html = link_addresses(body_html)
    body_html = copyable_contacts(body_html)
    body_html = BLOCK.sub(cite_block, body_html)
    for label, tip in TAG_TIPS.items():
        body_html = body_html.replace(
            f"<strong>{label}:</strong>",
            f'<strong class="tag {TAG_TONES[label]}" tabindex="0" '
            f'data-tip="{html.escape(tip, quote=True)}">{label}</strong>:',
        )
    body_html = body_html.replace(
        f"<strong>{ANALYSIS_LABEL}:</strong>",
        f'<strong class="tag tone-ai">{ANALYSIS_LABEL}</strong>:',
    )
    body_html = TAG_OR_OUTDATED_NOTE.sub(
        lambda found: (
            found[0]
            if found[0].startswith("<")
            else f'<span class="tag tone-caution">{found[0]}</span>'
        ),
        body_html,
    )
    body_html = body_html.replace(
        f"<strong>{UNCONFIRMED_MARK}</strong>",
        f'<span class="tag tone-caution partly-mark" tabindex="0" '
        f'data-tip="{html.escape(UNCONFIRMED_TIP, quote=True)}">{UNCONFIRMED_MARK}</span>',
    )
    items = "".join(
        f'<li id="src-{number}"><span class="source-number">[{number}]</span> '
        f"{link(html.escape(source['url'], quote=True), html.escape(source['title']))} "
        f'<span class="source-details">{html.escape(source["details"])}</span></li>'
        for number, source in sources.items()
    )
    sources_html = f'<h2>Sources</h2><ol class="sources">{items}</ol>' if items else ""
    return {"html": only_safe_html(body_html + sources_html), "sources": sources}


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
    if isinstance(error, InvalidInput):
        return str(error)
    return "Something went wrong while searching. Please try again in a minute."


def begin_run(slots: RunSlots, key: str, start_use: Callable[[], None]) -> None:
    """Take a run slot and record the use, or raise Refused saying why it can't start (slot
    given back)."""
    if refusal := slots.take(key):
        raise Refused(refusal, 429)
    try:
        start_use()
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
    start_use: Callable[[], None],
) -> Response:
    """Run `work` in the background and stream its events; one run per person, and only
    within the usage limits. `start_use` records the use or raises Refused."""
    begin_run(slots, key, start_use)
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
            emit("error", {"message": friendly_error(error)})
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


def save_run_summary(state: ResearchState, services: Services, stats: RunStatsStore | None) -> None:
    """One line for the quality dashboard (research/run_stats.py); never stops a brief."""
    if stats is None:
        return
    try:
        review = state.get("review")
        scores = {name: getattr(review, name).score for name in REVIEW_CRITERIA} if review else {}
        log = services.log.as_dict(services.budget)
        stats.add(run_summary(log, state.get("markdown", ""), scores))
    except Exception as error:  # the brief is already shown; this is bookkeeping
        services.log.echo(f"run summary not saved: {type(error).__name__}: {error}")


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


def research_work(
    start: ResearchState,
    save: Callable[[dict], None] | None = None,
    previous: tuple[dict, datetime] | None = None,
    shared: LinkStore | None = None,
    stats: RunStatsStore | None = None,
    known: KnownWebsites | None = None,
) -> Callable:
    """`save` keeps a finished brief for a signed-in account; a failed save is logged and
    never stops the brief. `previous` is the account's last brief on the company, and its
    differences from the new one are sent with it ("What changed since …"). `shared` holds
    everyone's useful links (research/shared_links.py): reused when under a month old,
    replaced by this brief's otherwise; failures there only cost credits."""

    def work(services: Services, emit: Callable[[str, dict], None]) -> None:
        check_unless_listed(start, services, known)
        emit("plan", {"steps": UPDATE_STEPS if start.get("previous") else BRIEF_STEPS})
        if shared and not start.get("previous"):  # an update reuses even more
            reuse_shared_links(start, shared, services)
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
                brief = {
                    "company": state["company"],
                    "markdown": state["markdown"],
                    **brief_html(state["markdown"], contents),
                }
                if record := start.get("previous"):
                    brief["update"] = {"since": record["researched_at"]}
                if previous:
                    old_brief, saved_at = previous
                    brief["changes"] = {
                        "since": saved_at.isoformat(),
                        "sections": changes_since(
                            old_brief.get("markdown", ""), state["markdown"], saved_at
                        ),
                    }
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
                emit("finished", {})  # the page is done; the review continues here
                sent = True
        if not sent:
            emit("error", {"message": "The brief couldn't be written. Please try again."})
        save_research_run(state, services)
        save_run_summary(state, services, stats)

    return work


def discovery_work(criteria, remember: Callable[[dict | None], None]) -> Callable:
    """`remember` keeps the search for a signed-in account (accounts/past_searches.py)."""

    def work(services: Services, emit: Callable[[str, dict], None]) -> None:
        emit("plan", {"steps": COMPANY_SEARCH_STEPS})
        state = run_discovery(criteria, services)
        sources = sources_by_id(state)
        answer = {
            "criteria": describe_criteria(criteria),
            "location": criteria.location,
            "headings": group_headings(criteria.location),
            "companies": [match_view(m, sources) for m in state.get("matches", [])],
            "note": nothing_local_note(criteria, state.get("matches", [])),
        }
        search = company_search(criteria, answer)
        remember(search)  # before the page hears, so its side panel can list this search
        emit("companies", answer | {"past_search": for_the_page(search)})
        save_discovery_run(state, services)

    return work


logger = logging.getLogger(__name__)


# ----- Pages and what search engines read -----

SITE_ADDRESS = "https://firmfinds.com"
SAMPLE_BRIEF = Path(__file__).parent / "sample_brief.md"
ROBOTS = f"User-agent: *\nDisallow: /api/\n\nSitemap: {SITE_ADDRESS}/sitemap.xml\n"
# Where to report a security problem (RFC 9116). It expires the day the domain's
# registration ends; renew both together.
SECURITY_TXT = (
    "Contact: mailto:hello@firmfinds.com\n"
    "Expires: 2027-10-23T00:00:00+00:00\n"
    "Preferred-Languages: en\n"
    f"Canonical: {SITE_ADDRESS}/.well-known/security.txt\n"
)


@dataclass(frozen=True)
class ToolPage:
    title: str
    description: str
    listed: bool = True  # False: needs an account or is personal, so kept out of search
    content: str | None = None  # a page of text shown in place of the tabs


TOOL_PAGES = {
    "/": ToolPage(
        "FirmFinds: Free Company Research with Cited Sources",
        "A free personal research suite for job hunts and sales calls: research companies, "
        "find jobs, and check every fact against its source.",
    ),
    "/companies": ToolPage(
        "Find Companies by Industry and Location | FirmFinds",
        "Describe the companies you're looking for by industry, location, and size, then "
        "research the ones that fit.",
    ),
    "/jobs": ToolPage(
        "Find Remote Jobs and Research the Employer | FirmFinds",
        "Find current remote jobs or the openings on a company's own careers page, then "
        "research the employer before you apply.",
    ),
    "/ask": ToolPage(
        "Ask Your Company Briefs | FirmFinds",
        "Ask questions across the company briefs saved to your account, answered only from "
        "their sources.",
        listed=False,
    ),
    "/saved": ToolPage(
        "Saved | FirmFinds", "The jobs and companies you saved on FirmFinds.", listed=False
    ),
    "/settings": ToolPage(
        "Settings | FirmFinds",
        "Change FirmFinds' theme, text size, font, and spacing, or delete your briefs or account.",
        listed=False,
    ),
    "/sign-in": ToolPage(
        "Sign in | FirmFinds", "Sign in to keep your briefs on every device.", listed=False
    ),
    "/create-account": ToolPage(
        "Create an account | FirmFinds",
        "Create a free FirmFinds account to keep your briefs on every device.",
        listed=False,
    ),
    "/about": ToolPage(
        "About FirmFinds: How a Cited Company Brief Is Made",
        "How FirmFinds researches a company, what each part of a brief means, and what the site "
        "stores.",
        content="about.html",
    ),
    "/legal": ToolPage(
        "Privacy and Terms | FirmFinds",
        "What FirmFinds keeps about you, who else handles it, how to delete it, and the terms for "
        "using the site.",
        content="legal.html",
    ),
}


def sitemap() -> str:
    paths = [path for path, page in TOOL_PAGES.items() if page.listed]
    urls = "".join(f"<url><loc>{SITE_ADDRESS}{path}</loc></url>" for path in paths)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>'
    )


@lru_cache
def tool_page_html(path: str) -> str:
    """The app's one page with this address's title, description, and canonical address."""
    page = TOOL_PAGES[path]
    head_tags = {
        r"<title>[^<]*</title>": f"<title>{page.title}</title>"
        + ("" if page.listed else '\n    <meta name="robots" content="noindex" />'),
        r'(?<=name="description"\n      content=")[^"]*': page.description,
        r'(?<=rel="canonical" href=")[^"]*': f"{SITE_ADDRESS}{path}",
        r'(?<=property="og:url" content=")[^"]*': f"{SITE_ADDRESS}{path}",
    }
    text = (STATIC_DIR / "index.html").read_text()
    for pattern, value in head_tags.items():
        text, replaced = re.subn(pattern, value, text, count=1)
        if not replaced:
            raise RuntimeError(f"index.html has no tag matching {pattern}")
    if page.content:
        text = text.replace("<!-- page content -->", (STATIC_DIR / page.content).read_text())
    return text


@lru_cache
def sample_brief() -> tuple[dict, datetime]:
    """A real brief (AMD's), given once to each guest's browser and each account as an
    ordinary past brief, dated the day it was written (2026-11-14). Noon UTC, so the
    date shown is the same day in every American time zone."""
    markdown = SAMPLE_BRIEF.read_text()
    company = markdown.split("\n", 1)[0].removeprefix("# ").strip()
    written = re.search(r"Brief generated (\d{4}-\d{2}-\d{2})", markdown)
    if not written:
        raise RuntimeError("sample_brief.md has no 'Brief generated' date")
    saved_at = datetime.fromisoformat(written.group(1)).replace(hour=12, tzinfo=UTC)
    return {"company": company, "markdown": markdown, **brief_html(markdown)}, saved_at


def tool_page(path: str) -> HTMLResponse:
    return HTMLResponse(tool_page_html(path))


# ----- The app -----


def outside_scripts() -> list[str]:
    """The address of each script index.html loads from another site."""
    page = (STATIC_DIR / "index.html").read_text()
    return re.findall(r'<script\b[^>]*?\bsrc="(https://[^"]+)"', page)


def content_security_policy() -> str:
    """Scripts only from this site and the pinned Supabase script; no inline script or
    style, so text that slips into the page's HTML still can't run (pentest, 2026-10-31).
    The outside script is named by its whole address: naming only its site would let
    every other file there run too (security cycle, 2026-11-09).
    The page talks only to this server and the Supabase project it signs in with."""
    supabase = host_of(page_settings()["supabase_url"] or "")
    connect = f"'self' https://{supabase}" if supabase else "'self'"
    scripts = " ".join(["'self'", *outside_scripts()])
    return (
        f"default-src 'self'; script-src {scripts}; style-src 'self'; "
        f"img-src 'self' data:; font-src 'self'; connect-src {connect}; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    )


# Device features the page never uses, switched off for it and anything it embeds.
UNUSED_FEATURES = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
    "microphone=(), payment=(), usb=()"
)


def security_headers(policy: str) -> dict[str, str]:
    return {
        "Content-Security-Policy": policy,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",  # older browsers' frame-ancestors
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
        "Permissions-Policy": UNUSED_FEATURES,
    }


FROM_ANOTHER_SITE = "This request came from another website, so it wasn't run."


# Every body the page sends (a report, settings, a saved job) is under 3 KB. Starlette reads
# a whole body into memory, so without a limit a few 100 MB bodies could use up the free
# server's 512 MB (pentest, 2026-10-31).
MAX_BODY_BYTES = 64_000
TOO_LARGE = "That request is too large."


class BodyLimit:
    """Refuses request bodies over MAX_BODY_BYTES, by their stated length or, without
    one, as soon as more than that has arrived."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        stated = dict(scope["headers"]).get(b"content-length", b"0")
        if not stated.isdigit() or int(stated) > MAX_BODY_BYTES:
            too_large = JSONResponse({"error": TOO_LARGE}, status_code=413)
            return await too_large(scope, receive, send)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        return await self.app(scope, limited_receive, send)


def visitor_address(request: Request) -> str:
    """The visitor's network address.

    On Render, requests pass Cloudflare, then Render's load balancer and a local proxy.
    Cloudflare puts the visitor's address in CF-Connecting-IP and rejects requests that
    try to set it themselves, so that header is used first. X-Forwarded-For can't be
    trusted the same way: its left entries are whatever the visitor sent, and its
    rightmost entry is one of Render's proxies, which changes from request to request
    (seen live 2026-10-23). Without CF-Connecting-IP (a laptop, the tests), the rightmost
    X-Forwarded-For entry or the direct connection is used."""
    cloudflare = request.headers.get("cf-connecting-ip", "").strip()
    if is_ip_address(cloudflare):
        return cloudflare
    forwarded = request.headers.get("x-forwarded-for", "")
    if entries := [entry.strip() for entry in forwarded.split(",") if entry.strip()]:
        return entries[-1]
    return request.client.host if request.client else "unknown"


def is_ip_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def with_shared_searches(make_services: MakeServices, store: object) -> MakeServices:
    """On the live site (usage counts in Postgres), search results are also kept in the
    database, so they survive Render's free server sleeping; otherwise they aren't kept."""
    if make_services is real_services and isinstance(store, PostgresStore):
        return partial(real_services, shared_searches=SharedSearches(store))
    return make_services


# Long only because FastAPI's routes live inside it; each route is a few lines.
def create_app(  # noqa: C901
    make_services: MakeServices = real_services,
    usage: Usage | None = None,
    sign_in: SignIn | None = None,
    salt: str | None = None,
    find_jobs: FindJobs | None = None,
    jobs_on_site: JobsOnSite | None = None,
    briefs: BriefStore | None = None,
    shared_links: LinkStore | None = None,
    run_stats: RunStatsStore | None = None,
    admin_user_ids: set[str] | None = None,
    reports: ReportStore | None = None,
    preferences: SettingsStore | None = None,
    known_websites: KnownWebsites | None = None,
    past_searches: PastSearchStore | None = None,
    saved_jobs: SavedStore | None = None,
    saved_companies: SavedStore | None = None,
) -> FastAPI:
    # No /docs, /redoc or /openapi.json: they would show visitors every route and its inputs.
    app = FastAPI(title="FirmFinds", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(BodyLimit)
    runs = app.state.runs = RunSlots()
    asking = app.state.asking = RunSlots(size=ASKS_AT_ONCE)
    # The page asks for uses left a few times per brief; 30 a minute is far more than that.
    limits_rate = app.state.limits_rate = RequestRate(per_minute=30)
    # Reports have their own limit: sharing the one above, a reader who had loaded the page
    # a few times was refused (found by the page check, 2026-10-30).
    reports_rate = app.state.reports_rate = RequestRate(per_minute=10)
    known_rate = app.state.known_rate = RequestRate(per_minute=60)
    usage = app.state.usage = usage or usage_from_env()
    make_services = with_shared_searches(make_services, usage.store)
    if known_websites is None and isinstance(usage.store, PostgresStore):
        known_websites = KnownWebsites(usage.store)
    briefs = app.state.briefs = briefs or briefs_for(usage.store)
    shared_links = app.state.shared_links = shared_links or links_for(usage.store)
    run_stats = app.state.run_stats = run_stats or run_stats_for(usage.store)
    reports = app.state.reports = reports or reports_for(usage.store)
    preferences = app.state.preferences = preferences or settings_for(usage.store)
    past_searches = app.state.past_searches = past_searches or past_searches_for(usage.store)
    saved_jobs = app.state.saved_jobs = saved_jobs or saved_for(usage.store, JOBS)
    saved_companies = app.state.saved_companies = saved_companies or saved_for(
        usage.store, COMPANIES
    )
    admins = admin_ids() if admin_user_ids is None else admin_user_ids
    sign_in = sign_in or sign_in_from_env()
    salt = salt or guest_salt()
    find_jobs = find_jobs or find_jobs_online
    jobs_on_site = jobs_on_site or jobs_on_company_site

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

    def check_limit(visitor: Person, kind: UseKind) -> None:
        """Refused if no use is left or the counts can't be read; records nothing."""
        try:
            refusal = usage.refusal(visitor, kind)
        except Exception:
            raise Refused(USAGE_UNAVAILABLE, 503) from None
        if refusal:
            raise Refused(refusal, 429)

    @app.exception_handler(Refused)
    async def refused(request: Request, error: Refused) -> JSONResponse:
        return JSONResponse({"error": str(error)}, status_code=error.status_code)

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
    add_page("/robots.txt", partial(PlainTextResponse, ROBOTS))
    add_page("/sitemap.xml", partial(Response, sitemap(), media_type="application/xml"))
    add_page("/.well-known/security.txt", partial(PlainTextResponse, SECURITY_TXT))

    # Browsers and search engines ask for this address on their own.
    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "favicon.ico")

    @app.get("/health")
    def health() -> dict:
        """Render checks this to know the app is up."""
        return {"status": "ok"}

    @app.get("/api/settings")
    def settings() -> dict:
        """What the page needs to offer sign-in (nothing secret)."""
        return page_settings()

    # ----- Briefs saved to the signed-in account (accounts/briefs.py) -----

    def account(request: Request) -> str:
        """The signed-in account's id; Refused for guests and for too many requests."""
        visitor = person(request)
        if not visitor.user_id:
            raise Refused(SIGN_IN_FOR_BRIEFS, 401)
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
            saved_jobs.delete_all(user_id)
            saved_companies.delete_all(user_id)
            past_searches.delete_all(user_id)
            preferences.delete_account(user_id)
        except Exception:
            return JSONResponse({"error": SETTINGS_UNAVAILABLE}, status_code=503)
        return JSONResponse({"deleted": True})

    @app.get("/api/sample-brief")
    def the_sample_brief() -> Response:
        """For a guest's browser to keep once (app.js); accounts get it below."""
        brief, saved_at = sample_brief()
        return JSONResponse(brief | {"saved_at": saved_at.isoformat()})

    @app.get("/api/briefs")
    def saved_briefs(request: Request) -> Response:
        user_id = account(request)
        sample, sample_at = sample_brief()
        try:
            briefs.give_once(user_id, sample["company"], sample, sample_at)
        except Exception as error:  # the account's own briefs still load
            logger.warning("Couldn't give the sample brief: %s", type(error).__name__)

        def listed(saved: SavedBrief) -> dict:
            # Listed as "AMD (Example)" until the account researches AMD itself (2026-11-14).
            is_sample = saved.company == sample["company"] and saved.saved_at == sample_at
            return saved.as_json() | ({"example": True} if is_sample else {})

        return or_unavailable(
            BRIEFS_UNAVAILABLE,
            lambda: JSONResponse({"briefs": [listed(b) for b in briefs.recent(user_id)]}),
        )

    @app.get("/api/briefs/{brief_id}")
    def saved_brief(request: Request, brief_id: int) -> Response:
        user_id = account(request)

        def answer() -> Response:
            brief = briefs.get(user_id, brief_id)
            if brief is None:
                return JSONResponse({"error": BRIEF_NOT_FOUND}, status_code=404)
            # The research record is for later runs, not the page.
            return JSONResponse({k: v for k, v in brief.items() if k != "research"})

        return or_unavailable(BRIEFS_UNAVAILABLE, answer)

    @app.delete("/api/briefs/{brief_id}")
    def delete_saved_brief(request: Request, brief_id: int) -> Response:
        user_id = account(request)
        return or_unavailable(
            BRIEFS_UNAVAILABLE,
            lambda: JSONResponse({"deleted": int(briefs.delete(user_id, brief_id))}),
        )

    @app.delete("/api/briefs")
    def delete_all_saved_briefs(request: Request) -> Response:
        user_id = account(request)
        return or_unavailable(
            BRIEFS_UNAVAILABLE, lambda: JSONResponse({"deleted": briefs.delete_all(user_id)})
        )

    def keep_search(visitor: Person, search: dict | None) -> None:
        """Keeps a signed-in account's search; a failure never costs the reader the answer."""
        if not search or not visitor.user_id:
            return
        try:
            past_searches.save(visitor.user_id, search)
        except Exception as error:
            logger.warning("Couldn't keep a past search: %s", type(error).__name__)

    @app.get("/api/past-searches")
    def past_search_list(request: Request, tool: str = "") -> Response:
        user_id = account(request)
        if tool not in TOOLS:
            return JSONResponse({"error": "Pick a tool."}, status_code=400)
        return or_unavailable(
            PAST_SEARCHES_UNAVAILABLE,
            lambda: JSONResponse({"items": past_searches.list(user_id, tool)}),
        )

    @app.get("/api/past-searches/{search_id}")
    def past_search(request: Request, search_id: int) -> Response:
        user_id = account(request)

        def answer() -> Response:
            found = past_searches.get(user_id, search_id)
            if found is None:
                return JSONResponse({"error": PAST_SEARCH_GONE}, status_code=404)
            return JSONResponse(found)

        return or_unavailable(PAST_SEARCHES_UNAVAILABLE, answer)

    @app.delete("/api/past-searches/{search_id}")
    def delete_past_search(request: Request, search_id: int) -> Response:
        user_id = account(request)
        return or_unavailable(
            PAST_SEARCHES_UNAVAILABLE,
            lambda: JSONResponse({"deleted": int(past_searches.delete(user_id, search_id))}),
        )

    @app.delete("/api/past-searches")
    def delete_all_past_searches(request: Request, tool: str = "") -> Response:
        user_id = account(request)
        if tool not in TOOLS:
            return JSONResponse({"error": "Pick a tool."}, status_code=400)

        def answer() -> Response:
            past_searches.delete_all(user_id, tool)
            return JSONResponse({"deleted": True})

        return or_unavailable(PAST_SEARCHES_UNAVAILABLE, answer)

    def saved_list(
        path: str,
        store: SavedStore,
        sent_as: type[BaseModel],
        clean: Callable[[dict[str, Any]], dict],
        unavailable: str,
    ) -> None:
        """List, save and remove routes for one of the account's saved lists
        (accounts/saved_items.py). Guests keep theirs in the browser."""

        def listed(request: Request) -> Response:
            user_id = account(request)
            return or_unavailable(unavailable, lambda: JSONResponse({"items": store.list(user_id)}))

        def saved(request: Request, item: dict[str, Any]) -> Response:
            user_id = account(request)
            try:
                cleaned = clean(sent_as.model_validate(item).model_dump())
            except ValidationError:
                return JSONResponse({"error": CANT_SAVE}, status_code=400)
            except BadSaved as problem:
                return JSONResponse({"error": str(problem)}, status_code=400)
            return or_unavailable(unavailable, lambda: JSONResponse(store.save(user_id, cleaned)))

        def removed(request: Request, item_id: int) -> Response:
            user_id = account(request)
            return or_unavailable(
                unavailable, lambda: JSONResponse({"deleted": int(store.delete(user_id, item_id))})
            )

        app.add_api_route(path, listed, methods=["GET"])
        app.add_api_route(path, saved, methods=["POST"])
        app.add_api_route(f"{path}/{{item_id}}", removed, methods=["DELETE"])

    saved_list(
        "/api/saved-jobs",
        saved_jobs,
        JobToSave,
        clean_job,
        SAVED_JOBS_UNAVAILABLE,
    )
    saved_list(
        "/api/saved-companies",
        saved_companies,
        CompanyToSave,
        clean_company,
        SAVED_COMPANIES_UNAVAILABLE,
    )

    @app.post("/api/ask")
    def ask(request: Request, sent: Question) -> Response:
        """An answer from the signed-in account's saved briefs only (ask/answer.py): one
        question at a time per account, from its own hourly pool, no search credits."""
        visitor = person(request)
        if not visitor.user_id:
            return JSONResponse({"error": SIGN_IN_TO_ASK}, status_code=401)
        if not (cleaned := clean_question(sent.question)):
            return JSONResponse({"error": BAD_QUESTION}, status_code=400)
        if asking.take(visitor.key):
            return JSONResponse({"error": ASKING}, status_code=429)
        try:
            # The limit first: reading every saved brief is the costly part. Regression
            # (sweep, 2026-11-06): 200 questions over the limit read them all 200 times.
            check_limit(visitor, "ask")
            try:
                saved = briefs.everything(visitor.user_id)
            except Exception:
                return JSONResponse({"error": BRIEFS_UNAVAILABLE}, status_code=503)
            if not saved:
                return JSONResponse({"error": NO_BRIEFS_TO_ASK}, status_code=404)
            use(visitor, "ask")
            budget, log = ask_budget(), RunLog("ask", echo=lambda _: None)
            try:
                answer = answer_question(cleaned, saved, make_services("ask", budget, log))
            except Exception:
                return JSONResponse({"error": ASK_FAILED}, status_code=503)
            finally:
                with contextlib.suppress(Exception):
                    log.save(budget, {})
            return JSONResponse(answer | {"question": cleaned})
        finally:
            asking.give_back(visitor.key)

    @app.get("/api/dashboard")
    def dashboard(request: Request) -> Response:
        """Cost and quality of recent runs (research/run_stats.py), for the accounts in
        ADMIN_USER_IDS only; anyone else is told there is no such page. There is no
        /dashboard address (2026-10-30: even a page saying "Not found." told visitors
        a dashboard existed): admins open it from a Dashboard button that /api/limits's
        "admin" field reveals to them only."""
        visitor = person(request)
        if not visitor.user_id or visitor.user_id not in admins:
            return JSONResponse({"error": "Not found."}, status_code=404)
        now = datetime.now(UTC)
        try:
            questions = usage.store.count_since(now - timedelta(days=7), ("ask",))
            credits_left = usage.credits_left()
            recent_reports = reports.since(now - timedelta(days=DAYS_SHOWN))
            data = dashboard_data(
                run_stats,
                now,
                credits_left,
                questions,
                recent_reports,
                usage.credit_reserve,
                usage.limits(),
            )
        except Exception:
            return JSONResponse({"error": DASHBOARD_UNAVAILABLE}, status_code=503)
        return JSONResponse(data)

    @app.post("/api/report")
    def report_problem(request: Request, sent: ProblemReport) -> Response:
        """A reader's problem report on one line of a brief (research/reports.py): from
        anyone, guests too, at most 10 a minute each and a limit for everyone together,
        never recording who sent it."""
        visitor = person(request)
        if not reports_rate.allow(visitor.key):
            return JSONResponse({"error": TOO_MANY_REQUESTS}, status_code=429)
        try:
            report = clean_report(sent.company, sent.line, sent.reason, sent.note)
        except BadReport as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        try:
            saved = add_report(reports, report)
        except Exception:
            return JSONResponse({"error": REPORT_UNAVAILABLE}, status_code=503)
        if not saved:
            return JSONResponse({"error": TOO_MANY_REPORTS}, status_code=429)
        return JSONResponse({"ok": True})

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

    @app.get("/api/research")
    def research(
        request: Request, company: str = "", website: str = "", full: bool = False
    ) -> Response:
        """A brief. For an account whose last brief on the company is 1 day to 2 weeks past
        its last full research, an update (research/update.py) unless `full` is asked."""
        try:
            start = research_input(company, website)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        visitor = person(request)
        user_id = visitor.user_id
        save = (lambda brief: briefs.save(user_id, brief["company"], brief)) if user_id else None
        previous = None
        if user_id:
            try:
                previous = briefs.latest(user_id, start["company"])
            except Exception:
                previous = None  # no comparison this time; the brief itself still runs
        record = previous[0].get("research") if previous else None
        if not same_website(record, start["website"]):
            previous = None  # maybe another company with this name: nothing to compare with
        if record and not full and can_update(record, start["website"]):
            start["previous"] = record
        return stream_run(
            runs,
            visitor.key,
            make_services,
            start["company"],
            None,
            research_work(start, save, previous, shared_links, run_stats, known_websites),
            lambda: use(visitor, "research"),
        )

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
        return JSONResponse(lookup.model_dump(exclude={"unsure"}))

    @app.get("/api/discover")
    def discover(
        request: Request, industry: str = "", location: str = "", size: str = ""
    ) -> Response:
        try:
            criteria = clean_criteria(industry, location, size or None)
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        label = f"discover {criteria.industry} {criteria.location}"
        visitor = person(request)
        return stream_run(
            runs,
            visitor.key,
            make_services,
            label,
            discovery_budget(),
            discovery_work(criteria, partial(keep_search, visitor)),
            lambda: use(visitor, "discover"),
        )

    @app.get("/api/jobs")
    def jobs(
        request: Request,
        field: str = "",
        company: str = "",
        website: str = "",
        country: str = "",
        salary_min: str = "",
        salary_max: str = "",
        level: str = "",
    ) -> Response:
        """Remote jobs from Himalayas, or one company's jobs from its careers page, found
        through its own website when no careers board has it under its name. A few quick
        requests, so it doesn't take a run slot."""
        try:
            criteria = clean_job_criteria(
                field, company, country, salary_min, salary_max, level, website
            )
        except InvalidInput as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        visitor = person(request)
        use(visitor, "jobs")

        def look_up(name: str) -> WebsiteLookup:
            """Whether the company exists: 1 AI call, never a search credit (don't
            spend anything more on a company that doesn't exist)."""
            try:
                refusal = usage.try_start(visitor, "lookup")
                services = make_services(name, lookup_budget(), RunLog(name, echo=lambda _: None))
            except Exception as error:
                raise JobSearchUnavailable(CHECK_UNAVAILABLE) from error
            if refusal:
                raise JobSearchUnavailable(refusal)
            return find_company_websites(
                name, services, may_search=lambda: False, known=known_websites
            )

        try:
            found = find_jobs(criteria)
            if criteria.company and not found.found_company:
                found = jobs_on_site(criteria, look_up)
            answer = jobs_result(criteria, found)
            search = job_search(criteria, answer)
            keep_search(visitor, search)
            return JSONResponse(answer | {"past_search": for_the_page(search)})
        except JobSearchUnavailable as error:
            return JSONResponse({"error": str(error)}, status_code=503)
        except Exception:  # an answer from a job source in a shape nobody expected
            return JSONResponse({"error": JOBS_FAILED}, status_code=503)

    return app


app = create_app()
