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
