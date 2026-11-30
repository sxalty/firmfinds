"""The web page: paste a job, get a cited prep sheet, with live progress.

    uv run python -m firmfinds serve      then open http://127.0.0.1:8000

Each prep sheet researches the job's company as a brief (research/graph.py) and cuts the
sheet from it (prep/pack.py). The run streams Server-Sent Events to the page: "step"
(progress in plain English), then "pack" (the result), "error", and finally "done". The
stream ends as soon as the sheet is sent; saving the run's records finishes in the
background.
Each person has one run at a time until its result is shown, and at most
MAX_RUNS_AT_ONCE run in all (RunSlots), so a second click can't spend the free credits
twice.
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
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache, partial
from html.parser import HTMLParser
from pathlib import Path
from typing import Annotated, Any, Literal, cast

import markdown
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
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
from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.core.models import ResearchState
from firmfinds.core.run_log import RunLog, StepRecord
from firmfinds.core.shared_searches import SharedSearches
from firmfinds.core.urls import host_of
from firmfinds.discovery.known_websites import KnownWebsites
from firmfinds.discovery.lookup import find_company_websites, lookup_budget
from firmfinds.discovery.websites import GetText
from firmfinds.jobs.sources import FetchJson, fetch_json
from firmfinds.prep.company_pages import CompanyPages, company_pages
from firmfinds.prep.pack import (
    Pack,
    build_pack,
    job_footnote,
    job_lines,
    job_rows,
    pack_parts,
)
from firmfinds.prep.posting import (
    NOTHING_GIVEN,
    Posting,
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
from firmfinds.research.evidence import supporting_quote
from firmfinds.research.graph import (
    InvalidInput,
    WrongWebsite,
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
from firmfinds.research.run_stats import (
    RunStatsStore,
    dashboard_data,
    refused_summary,
    run_stats_for,
    sheet_summary,
)
from firmfinds.research.shared_links import LinkStore, fresh_links, links_for, useful_links
from firmfinds.research.update import UPDATE_AFTER, can_update, same_website
from firmfinds.services import MissingKeyError, Services, real_services

STATIC_DIR = Path(__file__).parent / "static"
BUSY = "Your other prep sheet is still running. Please wait for it to finish, then try again."
FULL = "FirmFinds is busy with other people's prep sheets. Please try again in a minute."
# Runs mostly wait on Tavily and the AI, so several at once are light for the server; what
# they may spend is limited by the uses (accounts/usage.py). MAX_RUNS_AT_ONCE in .env
# changes it. Measured 2026-10-29 with evals/parallel.py: 5 real briefs at once took 81 s
# in all (one alone takes 65-95 s) and raised memory from 209 to 286 MB (Render free: 512).
MAX_RUNS_AT_ONCE = 5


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
PACK_FAILED = (
    "The company was researched, but the prep sheet couldn't be put together. Please try again."
)
SETTINGS_UNAVAILABLE = "Couldn't reach your settings right now. Please try again in a minute."
DELETE_CONFIRMATION = "delete my account"
TYPE_TO_DELETE = f'To delete your account, type "{DELETE_CONFIRMATION}".'
DASHBOARD_UNAVAILABLE = "Couldn't load the dashboard right now. Please try again in a minute."
UNREADABLE_REQUEST = "FirmFinds couldn't read that request. Please reload the page and try again."

USAGE_UNAVAILABLE = (
    "Couldn't check your remaining uses right now, so nothing was started. "
    "Please try again in a minute."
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


# ----- Brief to HTML (the brief's text comes from web pages, so it is untrusted) -----

URL = re.compile(r"https://[^\s<>\"')\]]+")
CITATION = re.compile(r"\[(\d+)\]")
SOURCE_LINE = re.compile(r"^\[(\d+)\] (.*?) — (https://\S+)(.*?)\s*$")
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


# ----- The last step: only what a brief is made of reaches the page -----

ANY_TEXT = re.compile(r".*", re.DOTALL)
CLASS_NAMES = re.compile(r"[a-z -]+")
SAFE_CLASSES = {
    "citation",
    "copy",
    "partly-mark",
    "source-details",
    "source-number",
    "sources",
    "tag",
    "tone-ai",  # the "What this means (analysis)" label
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


def brief_html(
    markdown_text: str,
    contents: dict[str, str] | None = None,
    quote_of: Callable[[str, str], str | None] | None = None,
) -> dict[str, Any]:
    """The brief as safe HTML, plus each source's preview data for hovering.

    Each citation links straight to its source and carries the sentence from that source
    that best supports the claim it follows. `contents` maps source URLs to their text:
    URLs, because the numbers in the brief are display numbers, not internal source ids.
    `quote_of` (a line's words, a source's URL) gives the quote instead, for a prep pack,
    whose lines were quoted when their brief was written.
    """
    contents = contents or {}
    body, _, sources_text = markdown_text.partition("\n## Sources\n")
    sources = parse_sources(sources_text)

    def citation(number: str, claim: str) -> str:
        if number not in sources:
            return f"[{number}]"
        url = sources[number]["url"]
        quote = quote_of(claim, url) if quote_of else supporting_quote(claim, contents.get(url, ""))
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


# ----- A prep pack as HTML (prep/pack.py) -----


def claim_key(text: str) -> str:
    """A line's words without its source numbers or marks, to find the same line again."""
    text = CITATION.sub(" ", text).replace(UNCONFIRMED_MARK, " ").replace("*", "")
    return " ".join(text.lower().split())


class QuoteReader(HTMLParser):
    """Collects a brief's hover quotes: for each line, the quote each citation carries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.line: list[str] | None = None
        self.cited: list[tuple[str, str]] = []  # (source number, quote) in the open line
        self.found: dict[tuple[str, str], str] = {}  # (line's words, source number) -> quote

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("li", "p"):
            self.line, self.cited = [], []
        elif tag == "a" and self.line is not None:
            given = dict(attrs)
            if given.get("data-source") and given.get("data-quote"):
                self.cited.append((given["data-source"] or "", given["data-quote"] or ""))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("li", "p") and self.line is not None:
            key = claim_key("".join(self.line))
            for number, quote in self.cited:
                self.found.setdefault((key, number), quote)
            self.line = None

    def handle_data(self, data: str) -> None:
        if self.line is not None:
            self.line.append(data)


def brief_quotes(brief: dict) -> dict[tuple[str, str], str]:
    """{(a line's words, a source's URL): the quote shown under that citation} for a
    brief as sent to the page or saved."""
    reader = QuoteReader()
    with contextlib.suppress(Exception):  # a damaged saved brief just has no quotes
        reader.feed(str(brief.get("html") or ""))
        reader.close()
    sources = brief.get("sources") or {}
    return {
        (key, sources[number]["url"]): quote
        for (key, number), quote in reader.found.items()
        if isinstance(sources.get(number), dict) and sources[number].get("url")
    }


def copy_button(value: str, label: str | None = None) -> str:
    shown = html.escape(label or value)
    return (
        f'<button type="button" class="copy" data-copy="{html.escape(value, quote=True)}" '
        f'data-tip="Click to copy">{shown}</button>'
    )


def job_html(pack: Pack) -> str:
    """The fields the posting states. Company, role, pay, deadline and link copy on click
    (2026-11-16); the ones it doesn't state are named once underneath (on
    2026-11-17)."""
    items = []
    for label, value, copies in job_rows(pack.posting):
        if label == "Link" and copies:
            shown = f"{link(html.escape(value, quote=True), 'Open the posting')} · "
            shown += copy_button(value, "Copy link")
        else:
            shown = copy_button(value) if copies else html.escape(value)
        items.append(f"<li><strong>{label}:</strong> {shown}</li>")
    footnote = html.escape(job_footnote(pack.posting))
    return f"<h2>The job</h2><ul>{''.join(items)}</ul><p><em>{footnote}</em></p>"


def pack_html(pack: Pack, brief: dict) -> dict[str, Any]:
    """The pack for the page: its HTML, its numbered sources, and the whole pack as text.
    The cited sections are rendered like a brief; a line keeps the hover quotes its brief
    gave it, and a talking point shows the quotes of the facts it rests on."""
    parts = pack_parts(pack)
    quotes = brief_quotes(brief) | {
        (claim_key(text), url): quote for (text, url), quote in pack.page_quotes.items()
    }
    talk = pack.talk
    rests_on = {
        claim_key(line.text): [claim_key(fact.text) for fact in line.rests_on]
        for line in (
            *talk.talking_points,
            *talk.likely_questions,
            *talk.recruiter_questions,
            *talk.manager_questions,
        )
    }

    def quote_of(claim: str, url: str) -> str | None:
        key = claim_key(claim)
        for words in (key, *rests_on.get(key, [])):
            if quote := quotes.get((words, url)):
                return quote
        return None

    cited = "\n".join(parts[name] for name in ("head", "cited", "notes", "sources"))
    page = brief_html(cited, quote_of=quote_of)
    body = page["html"].replace("<h2>", job_html(pack) + "<h2>", 1)
    return {"html": only_safe_html(body), "sources": page["sources"], "markdown": parts["markdown"]}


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


logger = logging.getLogger(__name__)


# ----- Pages and what search engines read -----

SITE_ADDRESS = "https://firmfinds.com"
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
    content: str | None = None  # the page's own content, put into index.html's main area


TOOL_PAGES = {
    # The home page, the one tool: paste a job, get a prep sheet (2026-11-17; tried at
    # /new beside the old site's four tools, which are kept on the archive/old-tools branch).
    "/": ToolPage(
        "FirmFinds: A Cited Prep Sheet for Any Job in Two Minutes",
        "Paste a job link or posting and get a prep sheet in about two minutes: the job's "
        "details, a cited company snapshot, people to know, talking points, and questions to ask.",
        content="home.html",
    ),
    "/settings": ToolPage(
        "Settings | FirmFinds",
        "Change FirmFinds' look, motion, and how prep sheets behave, or download or delete your "
        "prep sheets or account.",
        listed=False,
    ),
    # The sign-in pop-up's own addresses open it over the home page.
    "/sign-in": ToolPage(
        "Sign in | FirmFinds",
        "Sign in to keep your prep sheets on every device.",
        listed=False,
        content="home.html",
    ),
    "/create-account": ToolPage(
        "Create an account | FirmFinds",
        "Create a free FirmFinds account to keep your prep sheets on every device.",
        listed=False,
        content="home.html",
    ),
    "/about": ToolPage(
        "About FirmFinds: How a Cited Prep Sheet Is Made",
        "How FirmFinds researches a job's company, what each part of a prep sheet means, and "
        "what the site stores.",
        content="about.html",
    ),
    "/legal": ToolPage(
        "Privacy and Terms | FirmFinds",
        "What FirmFinds keeps about you, who else handles it, how to delete it, and the terms for "
        "using the site.",
        content="legal.html",
    ),
}
# Addresses of the old site that now open the home page: the old tools (on the
# archive/old-tools branch since 2026-11-17), Saved, and the home page's trial address.
MOVED_TO_HOME = ("/new", "/prep", "/companies", "/jobs", "/ask", "/saved")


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
        # A shared link's preview names the page it opens, not the home page.
        r'(?<=property="og:title" content=")[^"]*': page.title,
        r'(?<=property="og:description"\n      content=")[^"]*': page.description,
    }
    text = (STATIC_DIR / "index.html").read_text()
    for pattern, value in head_tags.items():
        text, replaced = re.subn(pattern, value, text, count=1)
        if not replaced:
            raise RuntimeError(f"index.html has no tag matching {pattern}")
    if page.content:
        text = text.replace("<!-- page content -->", (STATIC_DIR / page.content).read_text())
    return text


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


# Device features the page never uses, switched off for it and anything it embeds. The
# microphone is the site's own only: a practice answer can be spoken (2026-11-19).
UNUSED_FEATURES = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
    "microphone=(self), payment=(), usb=()"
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
