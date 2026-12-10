"""Regular-expression denial of service (SoK: ReDoS, 2024).

The regexes in firmfinds/ run over text fetched from web pages, which an attacker controls
(they own a page the research step fetches or extracts). A pattern with catastrophic
backtracking lets one small page hang the run, burn its 150 s budget and CPU, and stall
every other visitor: nothing else is answered while a pattern runs.

The vulnerable work runs in a child process killed after a timeout, so a failing test
reports the ReDoS instead of hanging the whole suite.
"""

import multiprocessing as mp

from firmfinds.core.pages import readable_text
from firmfinds.research.checks import whole_company_revenue

START_UP_SECONDS = 60.0
# Not "fork": copying a process that has other threads running (the browser tests' servers)
# can deadlock the copy.
ctx = mp.get_context("forkserver")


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


# ----- Whole pages built to be slow -----
# A page may be 1 MB of anything. Patterns that start again from every "<a", "[" or letter
# took seconds on a few thousand characters and from minutes to an hour on a full page, and
# nothing else is answered while a pattern runs. Research cleans every page it reads
# (core/pages.py).

PAGE_CHARS = 1_000_000
SLOW_PAGE_SECONDS = 20.0  # each set takes about 2 s here; backtracking patterns never finish
CLEANER_SHAPES = ("![", "![a", "[", "[a", "![a](", "[a](")


def _page(shape: str) -> str:
    return shape * (PAGE_CHARS // len(shape))


def _clean_pages() -> None:
    for shape in CLEANER_SHAPES:
        readable_text(_page(shape), 100_000, "https://acme.example")


def test_a_page_built_to_be_slow_is_cleaned_in_seconds():
    assert completes_within(_clean_pages, (), SLOW_PAGE_SECONDS), (
        "readable_text() took too long on a 1 MB page: a pattern in core/pages.py starts "
        "again from every '[' or '!['"
    )


# ----- A fact built to be slow -----
# The revenue rule (research/checks.py) reads a fact an analyst wrote from web pages. Words
# that could be read two ways ("Q1 2026" as one word or two) made a run of them after the
# company's name take seconds at 220 characters, doubling with each pair.

FACT_SECONDS = 5.0
PERIOD_RUNS = ("Q1 2026 ", "fiscal 2026 ", "fiscal year 2026 ", "Q3 FY2026 ", "total ")


def _read_slow_facts() -> None:
    for words in PERIOD_RUNS:
        for form in ("Acme's ", "Acme reported "):
            whole_company_revenue(f"{form}{words * 60}profit was $5 million.", "Acme")


def test_a_fact_built_to_be_slow_is_read_in_seconds():
    assert completes_within(_read_slow_facts, (), FACT_SECONDS), (
        "whole_company_revenue() took too long: words in WHOLE_COMPANY_WORDS can be read "
        "more than one way"
    )
