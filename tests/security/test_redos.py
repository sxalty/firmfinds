"""Regular-expression denial of service (SoK: ReDoS, 2024).

The regexes in firmfinds/ run over text fetched from web pages, which an attacker controls
(they own a page the research step fetches or extracts). A pattern with catastrophic
backtracking lets one small page hang the run, burn its 150 s budget and CPU, and — because
runs share one global lock — stall every other visitor.

The vulnerable work runs in a child process killed after a timeout, so a failing test
reports the ReDoS instead of hanging the whole suite.
"""

import multiprocessing as mp
import time

from firmfinds.core.pages import PHONE as PAGES_PHONE
from firmfinds.core.pages import readable_text
from firmfinds.jobs.careers_site import boards_linked, careers_links, workdays_linked
from firmfinds.research.checks import PHONE_CANDIDATE

TIMEOUT_SECONDS = 3.0
START_UP_SECONDS = 60.0
# Not "fork": copying a process that has other threads running (the browser tests' servers)
# can deadlock the copy.
ctx = mp.get_context("forkserver")


def _run_readable_text(payload: str) -> None:
    readable_text(payload, 6000)


def _report_started_then_run(started, target, args) -> None:
    started.set()
    target(*args)


def completes_within(target, args, seconds: float) -> bool:
    """The clock starts once the child is running: importing the app can take longer than
    the limit, and a slow start isn't a hung regex."""
    started = ctx.Event()
    process = ctx.Process(target=_report_started_then_run, args=(started, target, args))
    process.start()
    assert started.wait(START_UP_SECONDS), "the child process never started"
    process.join(seconds)
    if process.is_alive():
        process.terminate()
        process.join()
        return False
    return True


# ----- readable_text: the LINK regex has nested quantifiers -----
# LINK = r"\[([^\]]*)\]\(((?:[^()]+|\([^()]*\))*)\)". On "[a](" followed by non-paren
# characters and no closing ")", "(?:[^()]+ ...)*" partitions that run exponentially many
# ways. readable_text() runs on every extracted page (research/graph.py), so a page
# containing such a token hangs the brief.


def test_readable_text_survives_an_unterminated_markdown_link():
    payload = "[a](" + "x" * 40  # 44 characters, no closing ")"
    assert completes_within(_run_readable_text, (payload,), TIMEOUT_SECONDS), (
        "readable_text() did not finish within "
        f"{TIMEOUT_SECONDS}s on a 44-character adversarial page (catastrophic backtracking "
        "in the LINK regex)"
    )


def test_readable_text_survives_an_adversarial_page_body():
    # The same token embedded in an otherwise ordinary page, as a real attacker would plant it.
    payload = "About us\n\nContact our team.\n\n[link](" + "a" * 42 + "\n\nMore text here."
    assert completes_within(_run_readable_text, (payload,), TIMEOUT_SECONDS), (
        f"readable_text() did not finish within {TIMEOUT_SECONDS}s on an adversarial page body"
    )


# ----- Sanity: the phone regexes are linear (checked, not vulnerable) -----


def test_phone_regexes_are_linear_on_large_input():
    blob = "+" + ("1 " * 60_000)
    start = time.perf_counter()
    PHONE_CANDIDATE.findall(blob)
    PAGES_PHONE.findall(blob)
    assert time.perf_counter() - start < 1.0


# ----- Whole pages built to be slow (security cycle, 2026-11-15) -----
# A page may be 1 MB of anything. Patterns that start again from every "<a", "[" or letter
# took seconds on a few thousand characters and from minutes to an hour on a full page, and
# nothing else is answered while a pattern runs. Find jobs reads a website the visitor
# names (jobs/careers_site.py); research cleans every page it reads (core/pages.py).

PAGE_CHARS = 1_000_000
SLOW_PAGE_SECONDS = 20.0  # each set takes about 2 s here; the old patterns never finished
CAREERS_SHAPES = ("a", "<a ", '<a href="x">', '<a href="/x"><<<<<<<<<<', "a.wd1.", "-")
CLEANER_SHAPES = ("![", "![a", "[", "[a", "![a](", "[a](")


def _page(shape: str) -> str:
    return shape * (PAGE_CHARS // len(shape))


def _read_careers_pages() -> None:
    for shape in CAREERS_SHAPES:
        page = _page(shape)
        careers_links("https://acme.example", page, "acme.example")
        workdays_linked(page)
        boards_linked(page)


def _clean_pages() -> None:
    for shape in CLEANER_SHAPES:
        readable_text(_page(shape), 100_000, "https://acme.example")


def test_a_careers_page_built_to_be_slow_is_read_in_seconds():
    assert completes_within(_read_careers_pages, (), SLOW_PAGE_SECONDS), (
        "reading a 1 MB careers page for its links took too long: a pattern in "
        "jobs/careers_site.py starts again from every '<a' or letter"
    )


def test_a_page_built_to_be_slow_is_cleaned_in_seconds():
    assert completes_within(_clean_pages, (), SLOW_PAGE_SECONDS), (
        "readable_text() took too long on a 1 MB page: a pattern in core/pages.py starts "
        "again from every '[' or '!['"
    )
