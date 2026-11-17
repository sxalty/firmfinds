"""Check the web page at phone, tablet, and desktop sizes in a real browser.

    uv run --with playwright --with axe-playwright-python python -m evals.page_check

One-time setup: uv run --with playwright python -m playwright install firefox

Runs FirmFinds with the offline fakes (no API keys, no credits), opens it in headless
Firefox, and goes through each screen: the research form, the company search tab, the
sign-in and create-account views, a finished brief, company results, the job search tab,
and job results. For each it
reports sideways scrolling, tap targets smaller than 44 x 44 px (Apple's and Google's
minimum; links inside sentences are exempt), and accessibility problems found by axe,
the standard automated checker. Screenshots go to runs/page_check/.
"""

import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.core.budget import Budget
from firmfinds.core.models import Candidate
from firmfinds.jobs.finder import Found, Job
from firmfinds.services import Services
from firmfinds.web.app import create_app
from tests.fakes import FakeLLM, FakeSearch, posting_text, site_result
from tests.web.test_app import no_job_board, no_job_page

# name -> (width, height, color scheme); dark mode is checked at phone size for contrast.
SIZES = {
    "phone": (390, 844, "light"),
    "phone-dark": (390, 844, "dark"),
    "tablet": (768, 1024, "light"),
    "desktop": (1280, 900, "light"),
    # Wide enough for the side panels: sections left, past briefs right (2026-10-28).
    "zoomed laptop": (960, 700, "dark"),
    "wide": (1440, 900, "light"),
}
SHOTS = Path("runs/page_check")
CANDIDATES = [
    Candidate(name=name, website=site, employees="150", location="Minneapolis", source_ids=[1])
    for name, site in [("Calabrio", "calabrio.com"), ("Jamf", "jamf.com"), ("Code42", "code42.com")]
]

JOBS = Found(
    [
        Job(
            title=title,
            company="Northwind Analytics",
            location="Remote (United States)",
            salary_min=salary,
            salary_max=salary and salary + 8000,
            currency="USD" if salary else "",
            seniority=seniority,
            posted="2026-10-20T09:00:00+00:00",
            contract="Full Time",
            category="Data Science",
            description="Build dashboards for the sales team and explain what the numbers mean.",
            apply_url="https://himalayas.app/companies/northwind/jobs/1",
        )
        for title, salary, seniority in [
            ("Graduate Data Analyst", 58000.0, None),
            ("Data Analyst", None, None),
        ]
    ],
    "Himalayas",
    "https://himalayas.app",
)

# Buttons and links that are too small to tap, ignoring links inside running text.
SMALL_TARGETS = """
() => [...document.querySelectorAll('button, a[href], input, select, summary')]
  .filter(el => {
    const box = el.getBoundingClientRect();
    if (!box.width || !box.height || getComputedStyle(el).visibility === 'hidden') return false;
    // Links and copy buttons inside a sentence are exempt (WCAG 2.5.8's inline exception).
    const inline = getComputedStyle(el).display === 'inline';
    const inText = inline && el.closest('p, li, td, .tip') && !el.classList.contains('button');
    return !inText && (box.width < 44 || box.height < 44);
  })
  .map(el => {
    const box = el.getBoundingClientRect();
    const name = (el.textContent || el.value || '').trim().slice(0, 30);
    const id = el.id ? '#' + el.id : '';
    const size = `${Math.round(box.width)}x${Math.round(box.height)}`;
    return `${el.tagName.toLowerCase()}${id} "${name}" ${size}`;
  })
"""
OVERFLOW = "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"


def fake_services(label, budget, log):
    log.runs_dir = Path(tempfile.mkdtemp())
    return Services(
        search=FakeSearch(),
        llm=FakeLLM(discovery_candidates=CANDIDATES),
        budget=budget or Budget(),
        log=log,
        check_site=lambda url, name: site_result(url, "confirmed"),
    )


def start_app() -> str:
    """FirmFinds with fakes on a free local port, in a background thread. Uses are
    unlimited here: the checker runs a brief and a company search at every size."""
    for setting in (
        "USES_PER_HOUR_GUEST",
        "USES_PER_HOUR_ALL_GUESTS",
        "USES_PER_HOUR_ALL",
        "USES_PER_DAY_ALL",
        "USES_PER_DAY_ALL_GUESTS",
        "LOOKUPS_PER_HOUR_GUEST",
        "LOOKUPS_PER_HOUR_ALL_GUESTS",
        "LOOKUPS_PER_DAY_ALL_GUESTS",
        "JOB_SEARCHES_PER_HOUR_GUEST",
        "JOB_SEARCHES_PER_HOUR_ALL_GUESTS",
        "JOB_SEARCHES_PER_DAY_ALL_GUESTS",
    ):
        os.environ[setting] = "1000"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(
        fake_services,
        usage=Usage(MemoryStore(), lambda: None),
        sign_in=SignIn(None),
        salt="x",
        find_jobs=lambda criteria: JOBS,
        # Prep for a job reads careers boards and pages: here none has anything.
        job_boards=no_job_board,
        job_pages=no_job_page,
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


SAMPLE_CHANGED_BRIEF = {
    "company": "Acme",
    "html": (
        "<h1>Acme</h1><h2>TL;DR</h2><ul><li>Sells software.</li></ul>"
        "<h2>Financial transparency</h2><ul>"
        "<li><strong>Reported:</strong> Revenue: Q3 2026 revenue was $1.21 billion. [1]</li>"
        "<li><strong>Reported:</strong> Free cash flow: $279 million. [1]</li></ul>"
        "<h2>People to know</h2><ul><li>Jane Doe, CEO [2]</li><li>Sam Roe, CTO [2]</li></ul>"
    ),
    "markdown": "# Acme",
    "sources": {},
    "changes": {
        "since": "2026-10-21T10:00:00+00:00",
        "sections": [
            {
                "title": "Financial transparency",
                "lines": [
                    {"kind": "removed", "text": "Revenue: Q2 2026 revenue was $1.12 billion."},
                    {"kind": "added", "text": "Revenue: Q3 2026 revenue was $1.21 billion."},
                ],
            },
            {"title": "People to know", "lines": [{"kind": "added", "text": "Sam Roe, CTO"}]},
        ],
    },
}


# The old revenue line sits in its own section, right above the line that replaced it.
OLD_LINE_IN_PLACE = """() => {
  const old = document.querySelector('.brief li.change-removed');
  const section = old.parentElement.previousElementSibling.textContent;
  return section === 'Financial transparency'
    && old.nextElementSibling.classList.contains('change-added');
}"""


def show_sample_changes(page) -> None:
    """ "What changed since …" marked green and red in each changed section, like a git
    diff (2026-10-28). Shown on a signed-in account's repeat brief, so the page draws a
    sample here."""
    page.evaluate("brief => showBrief(brief)", SAMPLE_CHANGED_BRIEF)
    page.locator(".brief li.change-removed").first.wait_for()
    if not page.evaluate(OLD_LINE_IN_PLACE):
        raise AssertionError("the old line isn't right above its new one in its section")


def turn_changes_off(page) -> None:
    page.click("#show-changes")
    if page.locator(".brief li.change-removed").first.is_visible():
        raise AssertionError("unticking 'Show changes' left the old lines showing")


def show_updated_brief(page) -> None:
    """An update's note with its Full research button (2026-10-28)."""
    brief = SAMPLE_CHANGED_BRIEF | {"update": {"since": "2026-10-21T10:00:00+00:00"}}
    page.evaluate("brief => showBrief(brief)", brief)
    page.get_by_role("button", name="Full research").wait_for()


def show_update_with_nothing_new(page) -> None:
    """One note saying what an update did and didn't check, not "No changes" under it,
    which made Full research look pointless (2026-10-29)."""
    since = "2026-10-25T10:00:00+00:00"
    brief = SAMPLE_CHANGED_BRIEF | {
        "update": {"since": since},
        "changes": {"since": since, "sections": []},
    }
    page.evaluate("brief => showBrief(brief)", brief)
    page.get_by_role("button", name="Full research").wait_for()
    shown = page.inner_text("#research-result")
    if "No changes since" in shown or "weren't rechecked" not in shown:
        raise AssertionError("an update with nothing new should say only what wasn't checked")


def show_as_pdf(page) -> None:
    """The brief as "Download PDF" prints it: the brief alone, no menus or buttons."""
    toolbar = page.inner_text("#research-result .toolbar")
    if "Download PDF" not in toolbar or "Download brief" in toolbar:
        raise AssertionError(f"the toolbar should offer only a PDF download: {toolbar!r}")
    page.evaluate("document.body.classList.add('printing-brief')")
    page.emulate_media(media="print")
    for hidden in (".top-bar", ".tabs", "#research-form", ".page-footer", ".toolbar"):
        if page.is_visible(hidden):
            raise AssertionError(f"{hidden} shows in the PDF")
    if not page.is_visible("#research-result .brief"):
        raise AssertionError("the brief is missing from the PDF")
    # Regression (2026-10-30): emails and phone numbers are copy buttons on screen, and
    # hiding the brief's buttons left "Email: [2]" with no address.
    if not page.is_visible("#research-result .brief button.copy"):
        raise AssertionError("contact details are missing from the PDF")


def open_briefs_panel(page, base: str) -> None:
    page.goto(base)
    tab_heights = page.eval_on_selector_all(".tab", "tabs => tabs.map(t => t.offsetHeight)")
    if max(tab_heights) > 60:
        raise AssertionError(f"a tab label wraps onto several lines: heights {tab_heights}")
    # The menu is on every screen. Past briefs: beside the page on wide screens; on others
    # in the menu, collapsed until opened (not at the bottom of the page).
    if not page.is_visible("#briefs-button"):
        raise AssertionError("the Menu button should be on every screen")
    if page.viewport_size["width"] >= 940:
        if not page.is_visible("#saved-briefs-list li"):
            raise AssertionError("wide screens show past briefs beside the page")
        page.click("#briefs-button")
        if page.is_visible("#briefs-toggle") or not page.is_visible("#menu-settings-button"):
            raise AssertionError("on wide screens the menu has Settings, not past briefs")
        page.keyboard.press("Escape")
        return
    if page.is_visible("#saved-briefs"):
        raise AssertionError("past briefs shouldn't also sit at the bottom of the page")
    page.click("#briefs-button")
    if page.is_visible("#saved-briefs-list"):
        raise AssertionError("past briefs should start collapsed in the menu")
    page.click("#briefs-toggle")
    page.wait_for_selector("#briefs-drawer[open] #saved-briefs-list li", timeout=10_000)


def open_brief_from_panel(page) -> None:
    page.click("#saved-briefs-list li .link-button")
    page.wait_for_selector("#research-result .brief", timeout=10_000)
    if page.is_visible("#briefs-drawer"):
        raise AssertionError("the panel should close when a brief is opened from it")


def open_jump_list(page) -> None:
    """Menu → Jump to spot lists the open brief's sections (narrower screens only)."""
    if page.viewport_size["width"] >= 940:
        return  # the sections show beside the page there
    page.click("#briefs-button")
    page.click("#jump-toggle")
    page.wait_for_selector("#jump-list li", timeout=5_000)
    if "People to know" not in page.inner_text("#jump-list"):
        raise AssertionError("Jump to spot doesn't list the brief's sections")


def jump_to_section(page) -> None:
    if page.viewport_size["width"] >= 940:
        return
    page.click("#jump-list >> text=People to know")
    page.wait_for_timeout(800)  # the smooth scroll
    if page.is_visible("#briefs-drawer"):
        raise AssertionError("the menu should close after jumping")
    top = page.eval_on_selector(
        "#research-result .brief h2 >> text=People to know", "h => h.getBoundingClientRect().top"
    )
    if not 0 <= top < page.viewport_size["height"] / 2:
        raise AssertionError(f"People to know isn't near the top after jumping (top {top})")


def open_settings(page, base: str) -> None:
    """Settings as a guest (Menu → Settings, a page of its own since 2026-11-09): display
    choices only, kept in this browser."""
    page.goto(base)
    page.click("#briefs-button")
    page.click("#menu-settings-button")
    page.wait_for_selector("#settings-page:not([hidden]) #settings-display fieldset")
    if not page.url.endswith("/settings"):
        raise AssertionError("Settings should have its own address")
    if page.is_visible("#settings-account") or not page.is_visible("#settings-guest-note"):
        raise AssertionError("guests should see display settings only, with the sign-in note")


def apply_settings(page) -> None:
    """Dark, largest text, Lato, compact: they change the page at once and stay after a
    reload (the browser's copy, applied before the page is drawn)."""
    for name, value in (
        ("theme", "dark"),
        ("text_size", "largest"),
        ("font", "lato"),
        ("spacing", "compact"),
    ):
        page.check(f"input[name=setting-{name}][value={value}]")
    page.keyboard.press("Escape")
    page.reload()
    root = page.eval_on_selector(
        "html", "h => [h.dataset.theme, h.dataset.text, h.dataset.font, h.dataset.spacing]"
    )
    if root != ["dark", "largest", "lato", "compact"]:
        raise AssertionError(f"settings didn't stay after a reload: {root}")
    size = page.eval_on_selector("body", "b => getComputedStyle(b).fontSize")
    if size != "21px":
        raise AssertionError(f"Largest text should be 21px, not {size}")
    page.evaluate("localStorage.removeItem('firmfinds-settings')")


def confirm_delete_briefs(page, base: str) -> None:
    """Delete all briefs (in Settings, and the past briefs' Delete all) opens a confirm
    screen saying what will be deleted, here as a guest."""
    page.goto(base)
    page.evaluate("confirmDeleteAllBriefs()")
    page.wait_for_selector("#confirm-dialog[open]")
    if "Delete all your briefs?" not in page.inner_text("#confirm-dialog"):
        raise AssertionError("the confirm screen should say what will be deleted")


def open_new_home(page, base: str) -> None:
    """The new home page at /new (2026-11-17): the job bar first, an example sheet,
    how it works, why to trust it, and the other tools."""
    page.goto(f"{base}/new")
    page.wait_for_selector(".home-hero #prep-form")
    text = page.inner_text("main")
    for part in ("Paste a job.", "What a prep sheet looks like", "How it works", "Find jobs"):
        if part not in text:
            raise AssertionError(f"the new home page has no {part!r}")


def open_about(page, base: str) -> None:
    """Menu → About: how a brief is made, an example brief with its parts numbered and
    explained, the labels, and what's stored."""
    page.goto(base)
    page.click("#briefs-button")
    page.click("#menu-help-button")
    page.wait_for_selector(".help-sample")
    text = page.inner_text("main")
    for part in ("How a brief is made", "An example", "What's stored", "Estimate"):
        if part not in text:
            raise AssertionError(f"About is missing {part!r}")


def show_searching_paused(page, base: str) -> None:
    """The month's web searches used up: Research says so up front, its button is off, and
    the note points to what still works."""
    limits = {
        "signed_in": False,
        "email": None,
        "allowed": 3,
        "left": 3,
        "next_back_at": None,
        "signed_in_allowed": 6,
        "searching_paused": True,
    }
    page.route("**/api/limits", lambda route: route.fulfill(json=limits))
    page.goto(base)
    page.wait_for_selector("#panel-research .searching-paused")
    if not page.is_disabled("#research-button") or not page.is_disabled("#research-example"):
        raise AssertionError("Research and its example should be off while searching is paused")
    if page.inner_text("#uses").strip():
        raise AssertionError("uses left this hour shouldn't show while searching is paused")
    if "Find jobs" not in page.inner_text("#panel-research .searching-paused"):
        raise AssertionError("the note should point to what still works")
    page.unroute("**/api/limits")


def fill_report(page) -> None:
    page.click("#research-result .toolbar >> text=Report a problem")
    page.wait_for_selector(".report-dialog[open]")
    page.check(".report-lines input >> nth=1")
    page.check("input[value=outdated]")
    page.fill("#report-note", "This person left in 2025.")


def send_report(page) -> None:
    page.click(".report-dialog >> text=Send report")
    page.wait_for_selector(".report-thanks", timeout=10_000)


def show_backup_note(page) -> None:
    """A brief written partly by a backup model. The models are up, so the note's line is
    added the way the server writes it (ai/lumen.py backup_note)."""
    page.keyboard.press("Escape")
    page.evaluate(
        """() => {
          const brief = document.querySelector('#research-result .brief');
          const line = document.createElement('li');
          line.textContent = 'The main AI model was down, so we downgraded to a backup '
            + 'model: beam-1.0 (write brief), beam-1.0 (fact check).';
          brief.querySelector('ul').append(line);
          showBackupNote(brief);
        }"""
    )
    if not page.is_visible("#research-result .brief .backup-note"):
        raise AssertionError("the backup-model note isn't at the top of the brief")


def fake_dashboard() -> dict:
    """Dashboard data like /api/dashboard's: 14 days, a few runs."""
    days = [f"2026-10-{day:02d}" for day in range(17, 31)]
    credits = [0, 0, 13, 27, 0, 14, 0, 0, 40, 26, 66, 11, 0, 3]
    run = {
        "started_at": "2026-10-30T10:19:32-05:00",
        "company": "Qualcomm",
        "mode": "saved links",
        "seconds": 49.7,
        "tavily_credits": 3,
        "free_reads": 9,
        "tokens": 191_889,
        "ai_calls": 21,
        "removed_claims": 1,
        "bullets": 31,
        "backup_models": [],
        "errors": 0,
        "accuracy": 4,
        "completeness": 3,
    }
    week = {
        "briefs": 9,
        "credits": 10.6,
        "tokens": 182_000,
        "seconds": 71.2,
        "removed_claims": 2.1,
        "bullets": 29.5,
        "accuracy": 3.8,
        "backup_share": 0.11,
        "error_share": 0.0,
    }
    return {
        "limits": [
            {"name": "Tavily's credit counter", "ok": True, "detail": "210 search credits left."},
            {
                "name": "Research for everyone",
                "ok": True,
                "detail": "Open: above the reserve of 100.",
            },
            {
                "name": "Guests' share of credits",
                "ok": False,
                "detail": "Paused: today guests stop below 215. Accounts can still research. "
                "Guests can start again in about 9 hours.",
            },
            {"name": "Everyone's uses today", "ok": True, "detail": "12 of 40 used."},
            {"name": "Guests' uses today", "ok": True, "detail": "8 of 20 used."},
        ],
        "credits_left": 476,
        "new_briefs_left": 34,
        "credits_per_new_brief": 11,
        "credit_reserve": 100,
        "models": [
            {"job": "Fact-checker", "main": "beam-1.0", "backups": ["qwen3.6-35b-a3b"]},
            {"job": "Writer, hidden reviewer", "main": "qwen3.6-35b-a3b", "backups": []},
        ],
        "per_day": [
            {"day": d, "briefs": (c + 10) // 11, "credits": c}
            for d, c in zip(days, credits, strict=True)
        ],
        "this_week": week,
        "last_week": week
        | {"briefs": 6, "credits": 13.3, "backup_share": 0.0, "error_share": 0.13},
        "questions_week": 3,
        "recent": [
            run,
            run
            | {
                "company": "Notion",
                "mode": "full",
                "tavily_credits": 11,
                "backup_models": ["beam-1.0"],
            },
        ],
        "today": "2026-10-30",
        "reports_week": 1,
        "reports": [
            {
                "created_at": "2026-10-30T11:02:00-05:00",
                "company": "Datadog",
                "line": "Olivier Pomel, CEO & Co-Founder [1]",
                "reason": "outdated",
                "note": "Check the leadership page.",
            }
        ],
    }


def show_dashboard(page, base: str) -> None:
    """The dashboard as an admin opens it: the Dashboard button, then the dialog. The
    check's app has no sign-in, so a stand-in admin session and stand-in data are given
    to this page only (test code, not the app's)."""
    page.route(
        "**/supabase.min.js", lambda route: route.fulfill(body="", content_type="text/javascript")
    )
    page.add_init_script(
        "window.supabase = { createClient: () => ({ auth: {"
        " onAuthStateChange: (callback) => { window.authCallback = callback;"
        " callback('SIGNED_IN', { access_token: 'admin',"
        " user: { id: 'admin-id', email: 'pat@example.com' } });"
        " return { data: { subscription: {} } }; },"
        " signOut: async () => ({}) } }) };"
    )
    settings = {"supabase_url": "https://auth.example", "supabase_key": "public"}
    page.route("https://auth.example/**", lambda route: route.fulfill(json={"external": {}}))
    page.route("**/api/settings", lambda route: route.fulfill(json=settings))
    limits = {
        "signed_in": True,
        "email": "pat@example.com",
        "allowed": 6,
        "left": 6,
        "next_back_at": None,
        "signed_in_allowed": 6,
        "admin": True,
    }
    limits_asked = []

    def answer_limits(route):
        limits_asked.append(route.request.url)
        if len(limits_asked) == 1:  # the first check is refused, as with too many requests
            route.fulfill(status=429, json={"error": "Too many requests."})
        else:
            route.fulfill(json=limits)

    page.route("**/api/limits", answer_limits)
    page.route("**/api/briefs", lambda route: route.fulfill(json={"briefs": []}))
    page.route("**/api/dashboard", lambda route: route.fulfill(json=fake_dashboard()))
    page.clock.install()
    page.goto(base)
    page.wait_for_selector("#sign-out-button:not([hidden])")
    # Regression (2026-10-30): a refused check hid Dashboard until the next sign-in; it's
    # now asked again 30 seconds later.
    page.wait_for_function("document.querySelector('#uses').textContent.includes('Too many')")
    page.clock.run_for(31_000)
    page.wait_for_selector("#dashboard-button", state="attached")
    # Regression (2026-10-30): the same sign-in repeats each time the tab comes back into
    # view; each repeat asked for "uses left" until it was refused, hiding Dashboard.
    asked = len(limits_asked)
    page.evaluate(
        "window.authCallback('SIGNED_IN', { access_token: 'admin2',"
        " user: { id: 'admin-id', email: 'pat@example.com' } })"
    )
    page.wait_for_timeout(300)
    if len(limits_asked) != asked:
        raise AssertionError("a repeated sign-in asked for the uses left again")
    # Regressions (2026-10-30): signed in, "Log out" wrapped and grew taller than the bar;
    # then, at phone width, it was pushed off the right edge.
    bar = page.eval_on_selector(".top-bar", "b => b.offsetHeight")
    tallest = max(page.eval_on_selector_all(".top-bar button", "bs => bs.map(b => b.offsetHeight)"))
    if bar > 61 or tallest > 48:
        raise AssertionError(
            f"the signed-in top bar wraps (bar {bar}px, tallest button {tallest}px)"
        )
    right = page.eval_on_selector("#sign-out-button", "b => b.getBoundingClientRect().right")
    if right > page.viewport_size["width"]:
        raise AssertionError(f"Log out is off the screen (its right edge at {right}px)")
    # Signed in, Settings also has Account (the two deletes, each with a confirm screen).
    page.route("**/api/account/settings", lambda route: route.fulfill(json={}))
    page.click("#briefs-button")
    page.click("#menu-settings-button")
    if not page.is_visible("#settings-account") or page.is_visible("#settings-guest-note"):
        raise AssertionError("signed in, Settings should show Account")
    page.click("#settings-delete-account")
    if not page.is_visible("#confirm-dialog[open] #confirm-input"):
        raise AssertionError("deleting the account should ask to type the confirmation")
    page.click("#confirm-cancel")
    page.keyboard.press("Escape")
    page.click("#briefs-button")
    page.click("#dashboard-button")
    page.wait_for_selector(".dashboard-dialog .chart-bar", timeout=10_000)
    page.focus(".chart-hit >> nth=10")  # the tooltip for the busiest day
    if "66 credits" not in page.inner_text(".dashboard-dialog .chart"):
        raise AssertionError("the chart's tooltip doesn't show the day's credits")


def back_to_screen(page) -> None:
    page.emulate_media(media="screen")
    page.evaluate("document.body.classList.remove('printing-brief')")


def forget_past_briefs(page) -> None:
    """Start as a first-time visitor: a past Acme brief would be offered instead of a new one."""
    page.evaluate("localStorage.clear()")
    page.reload()


def open_saved_page(page) -> None:
    page.click("#briefs-button")
    page.click("#menu-saved-button")
    page.wait_for_url("**/saved")


def save_a_job(page) -> None:
    page.locator("#jobs-result .save-jobs").first.click()
    page.wait_for_function(
        "document.querySelector('#jobs-result .save-jobs').textContent === 'Saved ✓'"
    )
    title = page.inner_text("#jobs-result .job h3 >> nth=0")
    open_saved_page(page)
    cards = page.locator("#saved-jobs-list .job")
    if cards.count() != 1 or page.inner_text("#saved-jobs-list .job h3") != title:
        raise AssertionError("the Saved page doesn't show the saved job's card")
    if not page.get_attribute("#saved-jobs-list .job a", "href").startswith("https://"):
        raise AssertionError("the saved job's card has no Apply link")


def remove_saved_job(page) -> None:
    page.click("#saved-jobs-list .save-jobs")
    page.wait_for_selector("#saved-jobs-empty:not([hidden])")
    if page.locator("#saved-jobs-list .job").count():
        raise AssertionError("the job's card is still on the Saved page after removing it")
    page.click("#home-link")
    page.wait_for_url(lambda url: not url.endswith("/saved"))
    if page.inner_text("#jobs-result .save-jobs >> nth=0") != "Save job":
        raise AssertionError("the job card still says Saved after removing it")
    page.evaluate("localStorage.removeItem('firmfinds.savedJobs')")


def save_two_companies(page) -> None:
    buttons = page.locator("#discover-result .save-companies")
    if buttons.count() < 2:
        raise AssertionError("company cards don't offer Save")
    for index in (0, 1):
        buttons.nth(index).click()
        page.wait_for_function(
            f"document.querySelectorAll('#discover-result .save-companies')[{index}]"
            ".textContent === 'Saved ✓'"
        )
    open_saved_page(page)
    page.click("#tab-saved-companies")
    page.wait_for_selector("#saved-companies-download:not([hidden])")
    if page.locator("#saved-companies-list .company").count() != 2:
        raise AssertionError("Saved companies doesn't show both saved cards")
    if not page.locator("#saved-companies-list .citation").count():
        raise AssertionError("the saved company cards lost their source numbers")


def download_companies(page) -> None:
    with page.expect_download() as waiting:
        page.click("#saved-companies-download")
    download = waiting.value
    if download.suggested_filename != "FirmFinds_saved_companies.csv":
        raise AssertionError(f"the download is named {download.suggested_filename}")
    lines = Path(download.path()).read_text(encoding="utf-8-sig").splitlines()
    if not lines[0].startswith('"Name","Website"') or len(lines) != 3:
        raise AssertionError(f"the CSV isn't a header and two companies: {lines[:3]}")


def research_saved_company(page) -> None:
    name = page.inner_text("#saved-companies-list .company h3 >> nth=0")
    page.click("#saved-companies-list .company >> nth=0 >> button.primary")
    page.wait_for_selector("#research-result .brief", timeout=30_000)
    if page.url.endswith("/saved") or page.input_value("#company") != name:
        raise AssertionError("Research on a saved card didn't research it on the main page")


def remove_saved_companies(page) -> None:
    page.go_back()
    page.wait_for_url("**/saved")
    page.click("#tab-saved-companies")
    for left in (1, 0):
        page.click("#saved-companies-list .save-companies >> nth=0")
        page.wait_for_function(
            f"document.querySelectorAll('#saved-companies-list .company').length === {left}"
        )
    page.wait_for_selector("#saved-companies-empty:not([hidden])")
    if not page.is_hidden("#saved-companies-download"):
        raise AssertionError("Download as CSV shows with nothing saved")
    page.evaluate("localStorage.removeItem('firmfinds.savedCompanies')")


def home_link_scrolls_to_top(page) -> None:
    page.click("#home-link")
    page.wait_for_url(lambda url: not url.endswith("/saved"))
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.click("#home-link")
    page.wait_for_function("() => window.scrollY === 0")


def expect_tab_title(page, title: str) -> None:
    if page.title() != title:
        raise AssertionError(f"the browser tab should say {title!r}, not {page.title()!r}")


def check_tab_title(page) -> None:
    """The browser tab names the open brief, only while the Research tab shows it."""
    expect_tab_title(page, "Acme · FirmFinds")
    page.click("#tab-jobs")
    expect_tab_title(page, "Find Remote Jobs and Research the Employer | FirmFinds")
    page.click("#tab-research")
    expect_tab_title(page, "Acme · FirmFinds")


def prep_screens(page, base: str):
    """Prep for a job (2026-11-16; on the new home page at /new since 2026-11-17): the form,
    the box grown for a pasted posting, the posting as read, the prep sheet below the bar."""

    def prep_form():
        wait_until_research_is_free(page)
        page.goto(f"{base}/new")
        page.wait_for_selector(".home-hero #prep-form")
        if not page.is_visible("#saved-packs"):
            raise AssertionError("Your prep sheets should show beside the new home page")

    yield "prep form", prep_form

    def prep_box_grown():
        page.fill("#prep-posting", posting_text())
        if "posting" not in (page.get_attribute("#prep-bar", "class") or ""):
            raise AssertionError("a pasted posting should grow the box")

    yield "prep box with a posting", prep_box_grown

    def prep_posting_read():
        page.click("#prep-button")
        page.wait_for_selector("#prep-job:not([hidden])", timeout=10_000)

    yield "prep posting read", prep_posting_read

    def prep_pack():
        # The website is found by an earlier screen's stand-in lookup, or asked for.
        page.wait_for_function(
            "document.querySelector('#panel-prep .brief, #prep-lookup.warn, #prep-lookup.ask')",
            timeout=30_000,
        )
        if not page.query_selector("#panel-prep .brief"):
            page.fill("#prep-website", "acme.example")
            page.click("#prep-button")
        page.wait_for_selector("#panel-prep .brief", timeout=30_000)
        if "Data Analyst Intern" not in page.inner_text("#saved-packs-list"):
            raise AssertionError("the sheet is missing from Your prep sheets")
        if "The posting doesn't say:" not in page.inner_text("#panel-prep .brief"):
            raise AssertionError("the pack should name once what the posting doesn't state")

    yield "prep sheet", prep_pack


def screens(page, base: str):
    """Each screen to check: (name, how to get there)."""
    yield "research form", lambda: page.goto(base)
    yield "company search tab", lambda: page.click("#tab-discover")

    def sign_in():
        page.goto(base)
        page.evaluate("document.querySelector('#sign-in-dialog').showModal()")
        page.evaluate("showView('sign-in')")

    yield "sign-in dialog", sign_in
    yield "create-account view", lambda: page.click("[data-view='sign-up']")

    def brief():
        page.goto(base)
        forget_past_briefs(page)
        expect_tab_title(page, "FirmFinds: Free Company Research with Cited Sources")
        page.fill("#company", "Acme")
        page.fill("#website", "acme.example")
        page.click("#research-button")
        page.wait_for_selector(".brief", timeout=30_000)
        if "Acme" not in page.inner_text("#saved-briefs-list"):
            raise AssertionError("the brief is missing from Your past briefs")
        wide = page.viewport_size["width"] >= 940
        if page.is_visible("#brief-outline") != wide:
            raise AssertionError(f"the section list should show only on wide screens ({wide})")
        check_tab_title(page)

    yield "finished brief", brief

    # "Download PDF" (2026-10-30): the only download; printing shows the brief alone.
    yield "brief as pdf", lambda: show_as_pdf(page)

    # Researching the same company within 24 hours offers the saved brief for free
    # instead of spending credits again (2026-10-28).
    def recent_brief_offer():
        back_to_screen(page)
        page.click("#research-button")
        page.wait_for_selector("#recent-brief:not([hidden])", timeout=10_000)

    yield "recent brief offer", recent_brief_offer

    def recent_brief_opened():
        page.click("text=Open it (free)")
        page.wait_for_selector(".notice:has-text('Saved brief from')", timeout=10_000)

    yield "recent brief opened", recent_brief_opened

    yield "what changed", lambda: show_sample_changes(page)
    yield "what changed, marks off", lambda: turn_changes_off(page)
    yield "updated brief note", lambda: show_updated_brief(page)
    yield "update, nothing new", lambda: show_update_with_nothing_new(page)

    def companies():
        page.goto(base)
        page.click("#tab-discover")
        page.click("#discover-example")
        page.click("#discover-button")
        page.wait_for_selector(
            "#discover-result:not([hidden]) li, #discover-result:not([hidden]) article",
            timeout=30_000,
        )

    yield "company results", companies

    # 2026-10-31: Save two company cards → Menu → Saved → Saved companies shows both cards
    # (with their sources); Download as CSV gives a header and two rows; Research on one
    # researches it on the main page; Back returns to /saved, where both are removed.
    yield "saved companies", lambda: save_two_companies(page)
    yield "saved companies download", lambda: download_companies(page)
    yield "saved company researched", lambda: research_saved_company(page)
    yield "saved companies removed", lambda: remove_saved_companies(page)
    yield "title goes home, then to the top", lambda: home_link_scrolls_to_top(page)

    def job_search():
        page.goto(base)
        page.click("#tab-jobs")

    yield "job search tab", job_search

    def jobs():
        page.click("#jobs-example")
        page.click("#jobs-button")
        page.wait_for_selector("#jobs-result:not([hidden]) .job", timeout=30_000)

    yield "job results", jobs

    # 2026-10-31: Save job → Menu → Saved shows its card with the Apply link; Saved ✓ there
    # removes it, and the title returns home. A guest here, so it's kept in this browser.
    yield "saved jobs", lambda: save_a_job(page)
    yield "saved job removed", lambda: remove_saved_job(page)

    # Regression (2026-10-27): all tabs shared one result area, so a job search replaced
    # the brief. Each tab now keeps its own result.
    def brief_after_jobs():
        page.goto(base)
        forget_past_briefs(page)
        page.fill("#company", "Acme")
        page.fill("#website", "acme.example")
        page.click("#research-button")
        page.click("#tab-jobs")
        page.click("#jobs-example")
        page.click("#jobs-button")
        page.wait_for_selector("#jobs-result:not([hidden]) .job", timeout=30_000)
        page.click("#tab-research")
        page.wait_for_selector("#research-result .brief", timeout=30_000)

    yield "brief kept after jobs", brief_after_jobs

    def ask_tab():
        page.goto(base)
        page.click("#tab-ask")

    yield "ask your briefs tab", ask_tab

    # 2026-10-30: the "Your briefs" panel, reporting a problem, and the backup-model note.
    yield "your briefs panel", lambda: open_briefs_panel(page, base)
    yield "brief from the panel", lambda: open_brief_from_panel(page)
    yield "menu jump list", lambda: open_jump_list(page)
    yield "jumped to a section", lambda: jump_to_section(page)
    yield "report a problem", lambda: fill_report(page)
    yield "report sent", lambda: send_report(page)
    yield "backup model note", lambda: show_backup_note(page)
    yield "settings", lambda: open_settings(page, base)
    yield "settings applied", lambda: apply_settings(page)
    yield "confirm deleting briefs", lambda: confirm_delete_briefs(page, base)

    yield "searching paused", lambda: show_searching_paused(page, base)
    yield "about", lambda: open_about(page, base)
    yield "new home page", lambda: open_new_home(page, base)

    yield "card research after a brief", lambda: research_card_after_a_brief(page, base)
    yield "second start refused", lambda: second_start_is_refused(page, base)
    yield "failures in plain words", lambda: failures_in_plain_words(page, base)
    yield "enter looks up once", lambda: enter_looks_up_once(page, base)
    yield "small fixes", lambda: small_fixes(page, base)

    yield from prep_screens(page, base)

    # Last: it replaces the page's sign-in with a stand-in for the rest of this size.
    yield "dashboard", lambda: show_dashboard(page, base)


def wait_until_research_is_free(page) -> None:
    page.wait_for_selector("#research-button:not([disabled])")
    page.wait_for_timeout(500)  # the run's slot comes back just after the brief is shown


def find_companies(page) -> None:
    page.click("#tab-discover")
    page.click("#discover-example")
    page.click("#discover-button")
    page.wait_for_selector("#discover-result .company", timeout=30_000)
    page.wait_for_timeout(500)


def research_card_after_a_brief(page, base: str) -> None:
    """Regression (sweep, 2026-11-06): after any brief, a card's Research dropped its
    confirmed website and looked one up, so the brief didn't start."""
    page.goto(base)
    forget_past_briefs(page)
    page.fill("#company", "Acme")
    page.fill("#website", "acme.example")
    page.click("#research-button")
    page.wait_for_selector(".brief", timeout=30_000)
    wait_until_research_is_free(page)
    find_companies(page)
    research = page.locator("#discover-result button", has_text="Research").first
    with page.expect_request("**/api/research*") as request:
        research.click()
    if "calabrio.com" not in request.value.url:
        raise AssertionError(f"the card's website wasn't used: {request.value.url}")
    wait_until_research_is_free(page)


def second_start_is_refused(page, base: str) -> None:
    """A card's Research during a running brief must leave the run and its form alone.
    The server never answers until the end, when the connection drops: that must read in
    plain words, not the browser's "NetworkError"."""
    page.goto(base)
    forget_past_briefs(page)
    find_companies(page)
    page.click("#tab-research")
    held = []
    page.route("**/api/research*", lambda route: held.append(route))
    page.fill("#company", "Acme")
    page.fill("#website", "acme.example")
    page.click("#research-button")
    page.wait_for_selector("#research-button[disabled]")
    page.click("#tab-discover")
    page.locator("#discover-result button", has_text="Research").first.click()
    page.wait_for_selector("#research-form .form-error:has-text('still running')")
    if page.input_value("#company") != "Acme" or len(held) != 1:
        raise AssertionError("a second start changed the form or sent a second request")
    held[0].abort()
    page.wait_for_selector("#research-form .form-error:has-text('Check your connection')")
    page.unroute("**/api/research*")


def failures_in_plain_words(page, base: str) -> None:
    """A stream cut short, and a sleeping server's HTML page, explained to the reader."""
    page.goto(base)
    forget_past_briefs(page)
    step = {"phase": "start", "stage": "Searching the web", "failed": False}
    body = f"event: step\ndata: {json.dumps(step)}\n\n"
    page.route(
        "**/api/research*",
        lambda route: route.fulfill(status=200, content_type="text/event-stream", body=body),
    )
    page.fill("#company", "Acme")
    page.fill("#website", "acme.example")
    page.click("#research-button")
    page.wait_for_selector("#panel-research .error-box:has-text('dropped before')")
    page.unroute("**/api/research*")
    page.route(
        "**/api/website*",
        lambda route: route.fulfill(status=502, content_type="text/html", body="<html>Bad</html>"),
    )
    page.fill("#website", "")
    page.fill("#company", "Calabrio")
    page.evaluate("lookUpWebsite()")
    page.wait_for_selector("#website-lookup:has-text('waking up')")
    page.unroute("**/api/website*")


def enter_looks_up_once(page, base: str) -> None:
    """Enter in the name box fires "change" and then submits: one lookup must answer both."""
    page.goto(base)
    forget_past_briefs(page)
    asked = []
    page.on(
        "request",
        lambda request: asked.append(request.url) if "/api/website" in request.url else None,
    )
    page.click("#company")
    page.keyboard.type("Calabrio")
    page.keyboard.press("Enter")
    page.wait_for_selector("#website-lookup:not(.busy)")
    page.wait_for_timeout(300)
    if len(asked) != 1:
        raise AssertionError(f"Enter sent {len(asked)} website lookups")


def small_fixes(page, base: str) -> None:
    """Sweep, 2026-11-06: a blocked clipboard is reported, a guest keeps one brief per
    company whatever its capitals, and very old listings don't count days."""
    page.goto(base)
    forget_past_briefs(page)
    page.fill("#company", "Acme")
    page.fill("#website", "acme.example")
    page.click("#research-button")
    page.wait_for_selector(".brief", timeout=30_000)
    wait_until_research_is_free(page)
    page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error()); }")
    page.click("button:has-text('Copy text')")
    page.wait_for_selector('button:has-text("Couldn\'t copy")')
    page.evaluate(
        "saveBrief({ company: 'acme', html: '', markdown: '', sources: {} })",
    )
    # The example brief every guest is given once is in the list too.
    stored = page.evaluate("savedBriefs().map((brief) => brief.company)")
    if [company for company in stored if company.lower() == "acme"] != ["acme"]:
        raise AssertionError(f"a guest's briefs differ only by capitals: {stored}")
    if page.evaluate("postedText('2020-01-01T00:00:00Z')") != "Over a year ago":
        raise AssertionError("a very old listing should say Over a year ago")
    page.evaluate("showSavedBriefs()")


def main() -> int:
    from axe_playwright_python.sync_playwright import Axe
    from playwright.sync_api import sync_playwright

    base = start_app()
    SHOTS.mkdir(parents=True, exist_ok=True)
    problems = 0
    with sync_playwright() as playwright:
        browser = playwright.firefox.launch()
        for size, (width, height, scheme) in SIZES.items():
            page = browser.new_page(
                viewport={"width": width, "height": height}, color_scheme=scheme
            )
            # Regression (2026-10-28): a script error on load (past briefs read the sign-in
            # token before it existed) left the page half working.
            script_errors: list[str] = []
            page.on("pageerror", lambda error, found=script_errors: found.append(str(error)))
            for name, go_there in screens(page, base):
                go_there()
                page.wait_for_timeout(300)
                overflow = page.evaluate(OVERFLOW)
                # Paper has nothing to tap: the PDF view skips the tap-size check.
                tappable = size.startswith("phone") and name != "brief as pdf"
                small = page.evaluate(SMALL_TARGETS) if tappable else []
                axe = Axe().run(page).response["violations"]
                shot = SHOTS / f"{size}-{name.replace(' ', '-')}.png"
                page.screenshot(path=str(shot), full_page=True)
                found = (overflow > 0) + len(small) + len(axe) + len(script_errors)
                problems += found
                counts = f"sideways {overflow:3}px  small taps {len(small):2}  axe {len(axe)}"
                print(f"{size:10} {name:22} {counts}")
                for error in script_errors:
                    print(f"           script error: {error}")
                script_errors.clear()
                for item in small:
                    print(f"           small: {item}")
                for violation in axe:
                    targets = [node["target"] for node in violation["nodes"]][:3]
                    rule = f"{violation['impact']}: {violation['id']}: {violation['help']}"
                    print(f"           axe {rule} {targets}")
            page.close()
        browser.close()
    print(f"\n{problems} problems. Screenshots: {SHOTS}/")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
