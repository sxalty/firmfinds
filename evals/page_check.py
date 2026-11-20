"""Check the web page at phone, tablet, and desktop sizes in a real browser.

    uv run --with playwright --with axe-playwright-python python -m evals.page_check

One-time setup: uv run --with playwright python -m playwright install firefox

Runs FirmFinds with the offline fakes (no API keys, no credits), opens it in headless
Firefox, and goes through each screen: the home page, the sign-in and create-account views,
a pasted posting as read, a finished prep sheet and its PDF, the menu, Settings, About,
Privacy and Terms, and the admin dashboard. For each it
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
    # Wide enough for the side panels: sections left, prep sheets right (2026-10-28).
    "zoomed laptop": (960, 700, "dark"),
    "wide": (1440, 900, "light"),
}
SHOTS = Path("runs/page_check")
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
        llm=FakeLLM(),
        budget=budget or Budget(),
        log=log,
        check_site=lambda url, name: site_result(url, "confirmed"),
    )


def start_app() -> str:
    """FirmFinds with fakes on a free local port, in a background thread. Uses are
    unlimited here: the checker builds several prep sheets at every size."""
    for setting in (
        "USES_PER_HOUR_GUEST",
        "USES_PER_HOUR_ALL_GUESTS",
        "USES_PER_HOUR_ALL",
        "USES_PER_DAY_ALL",
        "USES_PER_DAY_ALL_GUESTS",
        "LOOKUPS_PER_HOUR_GUEST",
        "LOOKUPS_PER_HOUR_ALL_GUESTS",
        "LOOKUPS_PER_DAY_ALL_GUESTS",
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
        # Prep for a job reads careers boards and pages: here none has anything.
        job_boards=no_job_board,
        job_pages=no_job_page,
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


def show_as_pdf(page) -> None:
    """The sheet as "Download PDF" prints it: the sheet alone, no menus, form or home page."""
    toolbar = page.inner_text("#prep-result .toolbar")
    if "Download PDF" not in toolbar:
        raise AssertionError(f"the toolbar should offer a PDF download: {toolbar!r}")
    page.evaluate("document.body.classList.add('printing-brief')")
    page.emulate_media(media="print")
    for hidden in (".top-bar", "#prep-form", ".page-footer", ".toolbar", ".home-section", "h1"):
        if page.is_visible(hidden):
            raise AssertionError(f"{hidden} shows in the PDF")
    if not page.is_visible("#prep-result .brief"):
        raise AssertionError("the prep sheet is missing from the PDF")
    # Regression (2026-10-30): copy buttons on screen must stay as text on paper.
    if not page.is_visible("#prep-result .brief button.copy"):
        raise AssertionError("the job's details are missing from the PDF")


def open_sheets_panel(page, base: str) -> None:
    """Your prep sheets: beside the page on wide screens; on others in the menu, collapsed
    until opened (not at the bottom of the page). The menu is on every screen."""
    back_to_screen(page)  # from the PDF view before it
    page.goto(base)
    if not page.is_visible("#menu-button"):
        raise AssertionError("the Menu button should be on every screen")
    if page.viewport_size["width"] >= 940:
        if not page.is_visible("#saved-packs-list li"):
            raise AssertionError("wide screens show the saved prep sheets beside the page")
        page.click("#menu-button")
        if page.is_visible("#packs-toggle") or not page.is_visible("#menu-settings-button"):
            raise AssertionError("on wide screens the menu has Settings, not the sheets")
        page.keyboard.press("Escape")
        return
    if page.is_visible("#saved-packs"):
        raise AssertionError("prep sheets shouldn't also sit at the bottom of the page")
    page.click("#menu-button")
    if page.is_visible("#saved-packs-list"):
        raise AssertionError("prep sheets should start collapsed in the menu")
    page.click("#packs-toggle")
    page.wait_for_selector("#menu-drawer[open] #saved-packs-list li", timeout=10_000)


def open_sheet_from_panel(page) -> None:
    page.click("#saved-packs-list li .link-button")
    page.wait_for_selector("#prep-result .notice:has-text('Saved prep sheet from')")
    if page.is_visible("#menu-drawer"):
        page.keyboard.press("Escape")


def open_jump_list(page) -> None:
    """Menu → In this prep sheet lists the open sheet's sections (narrower screens only)."""
    if page.viewport_size["width"] >= 940:
        return  # the sections show beside the page there
    page.click("#menu-button")
    page.click("#jump-toggle")
    page.wait_for_selector("#jump-list li", timeout=5_000)
    if "People to know" not in page.inner_text("#jump-list"):
        raise AssertionError("the menu doesn't list the sheet's sections")


def jump_to_section(page) -> None:
    if page.viewport_size["width"] >= 940:
        return
    page.click("#jump-list >> text=People to know")
    page.wait_for_timeout(800)  # the smooth scroll
    if page.is_visible("#menu-drawer"):
        raise AssertionError("the menu should close after jumping")
    top = page.eval_on_selector(
        "#prep-result .brief h2 >> text=People to know", "h => h.getBoundingClientRect().top"
    )
    if not 0 <= top < page.viewport_size["height"] / 2:
        raise AssertionError(f"People to know isn't near the top after jumping (top {top})")


def open_settings(page, base: str) -> None:
    """Settings as a guest (Menu → Settings, a page of its own since 2026-11-09): display
    choices only, kept in this browser."""
    page.goto(base)
    page.click("#menu-button")
    page.click("#menu-settings-button")
    page.wait_for_selector("#settings-page:not([hidden]) #settings-display fieldset")
    if not page.url.endswith("/settings"):
        raise AssertionError("Settings should have its own address")
    if page.is_visible("#settings-account") or not page.is_visible("#settings-guest-note"):
        raise AssertionError("guests should see display settings only, with the sign-in note")
    if page.is_visible(".home-hero"):
        raise AssertionError("the home page shouldn't show under Settings")


def apply_settings(page) -> None:
    """Dark, largest text and high contrast: they change the page at once and stay after a
    reload (the browser's copy, applied before the page is drawn). Font and spacing aren't
    offered."""
    if page.locator("input[name=setting-font], input[name=setting-spacing]").count():
        raise AssertionError("Settings should no longer offer a font or spacing")
    for name, value in (("theme", "dark"), ("text_size", "largest")):
        page.check(f"input[name=setting-{name}][value={value}]")
    page.get_by_role("switch", name="High contrast").check()
    page.keyboard.press("Escape")
    page.reload()
    root = page.eval_on_selector("html", "h => [h.dataset.theme, h.dataset.text]")
    if page.get_attribute("html", "data-contrast") != "more":
        raise AssertionError("High contrast didn't stay after a reload")
    if root != ["dark", "largest"]:
        raise AssertionError(f"settings didn't stay after a reload: {root}")
    size = page.eval_on_selector("body", "b => getComputedStyle(b).fontSize")
    if size != "24px":
        raise AssertionError(f"Largest text should be 24px, not {size}")
    page.evaluate("localStorage.removeItem('firmfinds-settings')")


def confirm_delete_sheets(page, base: str) -> None:
    """Delete all prep sheets (in Settings, and the list's Delete all) opens a confirm
    screen saying what will be deleted, here as a guest."""
    page.goto(base)
    page.evaluate("confirmDeleteAllPacks()")
    page.wait_for_selector("#confirm-dialog[open]")
    if "Delete all your prep sheets?" not in page.inner_text("#confirm-dialog"):
        raise AssertionError("the confirm screen should say what will be deleted")


def open_home(page, base: str) -> None:
    """The home page (2026-11-17): the job bar first, an example sheet, how it works,
    and why to trust it; none of the old site's tools."""
    page.goto(base)
    page.wait_for_selector(".home-hero #prep-form")
    text = page.inner_text("main")
    for part in ("Paste a job.", "What a prep sheet looks like", "How it works"):
        if part not in text:
            raise AssertionError(f"the home page has no {part!r}")
    for old in ("Find jobs", "Find companies", "Ask your briefs", "Research a company"):
        if old in text:
            raise AssertionError(f"the home page still offers {old!r}")
    expect_tab_title(page, "FirmFinds: A Cited Prep Sheet for Any Job in Two Minutes")


def old_addresses_go_home(page, base: str) -> None:
    """The old site's tools (archive/old-tools branch) and /new open the home page."""
    for old in ("/jobs", "/companies", "/ask", "/saved", "/new", "/prep"):
        page.goto(f"{base}{old}")
        if page.url.rstrip("/") != base:
            raise AssertionError(f"{old} should open the home page, not {page.url}")
    page.wait_for_selector(".home-hero #prep-form")


def open_about(page, base: str) -> None:
    """Menu → About: what's in a prep sheet, how the facts are found, an example, the
    labels, and what's stored."""
    page.goto(base)
    page.click("#menu-button")
    page.click("#menu-help-button")
    page.wait_for_selector(".help-sample")
    text = page.inner_text("main")
    for part in ("What's in a prep sheet", "An example", "What's stored", "Estimate"):
        if part not in text:
            raise AssertionError(f"About is missing {part!r}")
    for old in ("Find jobs", "Find companies", "Ask your briefs", "Report a problem"):
        if old in text:
            raise AssertionError(f"About still mentions {old!r}")


def open_legal(page, base: str) -> None:
    page.goto(f"{base}/legal")
    page.wait_for_selector("#page-content h1")
    if "Himalayas" in page.inner_text("main"):
        raise AssertionError("Privacy and Terms still names the old job search's source")


def show_searching_paused(page, base: str) -> None:
    """The month's web searches used up: the home page says so up front, and its button
    and example are off."""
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
    page.wait_for_selector("#panel-prep .searching-paused")
    if not page.is_disabled("#prep-button") or not page.is_disabled("#prep-example"):
        raise AssertionError("Build prep sheet and its example should be off while paused")
    if page.inner_text("#uses").strip():
        raise AssertionError("uses left this hour shouldn't show while searching is paused")
    page.unroute("**/api/limits")


def show_backup_note(page) -> None:
    """A sheet written partly by a backup model. The models are up, so the note's line is
    added the way the server writes it (ai/lumen.py backup_note)."""
    page.keyboard.press("Escape")
    page.evaluate(
        """() => {
          const brief = document.querySelector('#prep-result .brief');
          const line = document.createElement('li');
          line.textContent = 'The main AI model was down, so we downgraded to a backup '
            + 'model: beam-1.0 (write brief), beam-1.0 (fact check).';
          brief.querySelector('ul').append(line);
          showBackupNote(brief);
        }"""
    )
    if not page.is_visible("#prep-result .brief .backup-note"):
        raise AssertionError("the backup-model note isn't at the top of the sheet")


def fake_dashboard() -> dict:
    """Dashboard data like /api/dashboard's, made by the real dashboard_data from stand-in
    sheets over 14 days (the 7-day period's shape, with 14 days to chart)."""
    from datetime import UTC, datetime, timedelta

    from firmfinds.research.run_stats import MemoryRunStats, dashboard_data

    now = datetime(2026, 10, 30, 18, tzinfo=UTC)
    credits = [0, 0, 13, 27, 0, 14, 0, 0, 40, 26, 66, 11, 0, 3]
    sources = ["Greenhouse", "Lever", "the pasted text", "Ashby", "Greenhouse", "the page"]
    found = ["list", "lookup", "posting", "typed", "list", "search"]
    stats = MemoryRunStats()
    for day, spent in enumerate(credits):
        for n in range((spent + 10) // 11):
            stats.add(
                {
                    "kind": "sheet",
                    "started_at": (now - timedelta(days=13 - day, hours=n)).isoformat(),
                    "company": ["Qualcomm", "Notion", "Figma", "Ramp"][(day + n) % 4],
                    "role": "Software Engineering Intern",
                    "source": sources[(day + n) % len(sources)],
                    "site": "boards.greenhouse.io",
                    "found_by": found[(day + n) % len(found)],
                    "fields": ["Skills", "Pay", "Location"][: 1 + (day + n) % 3],
                    "points": 3,
                    "questions": 7,
                    "dropped": n % 2,
                    "empty_sections": (day + n) % 3 == 0,
                    "likely_questions": 5,
                    "values": 4 if n % 2 else 0,
                    "interview_steps": 3 if n % 3 else 0,
                    "brief": ["new", "update", "reused"][(day + n) % 3],
                    "seconds": 40 + 3 * day + n,
                    "tavily_credits": round(spent / ((spent + 10) // 11), 1),
                    "tokens": 190_000,
                    "errors": int(day == 9 and n == 0),
                    "backup_models": ["beam-1.0"] if day == 4 else [],
                }
            )
    stats.add(
        {
            "kind": "refused",
            "started_at": (now - timedelta(days=1)).isoformat(),
            "company": "linkedin.com",
            "site": "linkedin.com",
            "reason": "unreadable",
        }
    )
    limits = [
        {"name": "Tavily's credit counter", "ok": True, "detail": "210 search credits left."},
        {"name": "Research for everyone", "ok": True, "detail": "Open: 210 credits left."},
        {"name": "Everyone's uses today", "ok": False, "detail": "40 of 40 used."},
        {"name": "Guests' uses today", "ok": True, "detail": "8 of 20 used."},
    ]
    return dashboard_data(stats, now, 476, 15, limits=limits, days=14)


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
    page.route("**/api/prep-packs", lambda route: route.fulfill(json={"packs": []}))
    page.route("**/api/dashboard*", lambda route: route.fulfill(json=fake_dashboard()))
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
    page.click("#menu-button")
    page.click("#menu-settings-button")
    if not page.is_visible("#settings-account") or page.is_visible("#settings-guest-note"):
        raise AssertionError("signed in, Settings should show Account")
    page.click("#settings-delete-account")
    if not page.is_visible("#confirm-dialog[open] #confirm-input"):
        raise AssertionError("deleting the account should ask to type the confirmation")
    page.click("#confirm-cancel")
    page.keyboard.press("Escape")
    page.click("#menu-button")
    page.click("#dashboard-button")
    page.wait_for_selector("#dashboard-page .chart-bar", timeout=10_000)
    band = "#dashboard-page canvas.band-dots"
    if not page.is_visible("#menu-button") or not page.is_visible(band):
        raise AssertionError("the dashboard should keep the top bar's menu and the dotted band")
    credits_chart = ".dashboard-section:has(h2:text-is('Tavily credits per day')) .chart"
    page.focus(f"{credits_chart} .chart-hit >> nth=10")  # the tooltip for the busiest day
    if "66 Tavily credits" not in page.inner_text(credits_chart):
        raise AssertionError("the chart's tooltip doesn't show the day's credits")
    text = page.inner_text("#dashboard-page")
    for part in ("At a glance", "Where postings come from", "linkedin.com", "Sheet quality"):
        if part not in text:
            raise AssertionError(f"the dashboard has no {part!r}")


def back_to_screen(page) -> None:
    page.emulate_media(media="screen")
    page.evaluate("document.body.classList.remove('printing-brief')")


def forget_saved_sheets(page) -> None:
    """Start as a first-time visitor, with no prep sheets kept in this browser."""
    page.evaluate("localStorage.clear()")
    page.reload()


def home_link_scrolls_to_top(page, base: str) -> None:
    page.goto(f"{base}/settings")
    page.click("#home-link")
    page.wait_for_selector(".home-hero #prep-form")
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    page.click("#home-link")
    page.wait_for_function("() => window.scrollY === 0")


def expect_tab_title(page, title: str) -> None:
    if page.title() != title:
        raise AssertionError(f"the browser tab should say {title!r}, not {page.title()!r}")


def wait_until_free(page) -> None:
    page.wait_for_selector("#prep-button:not([disabled])")
    page.wait_for_timeout(500)  # the run's slot comes back just after the sheet is shown


def practice_screens(page):
    """Practice interview (2026-11-19): the question screen, then feedback with a follow-up."""

    def practice_question():
        page.click("#prep-result .practice-start button")
        page.wait_for_selector("#practice-dialog[open] #practice-answer")

    def practice_feedback():
        page.fill(
            "#practice-answer",
            "At the campus club last spring, sign-ups were dropping. I built a SQL dashboard "
            "of weekly sign-ups. The board moved the event night, so sign-ups rose 20%.",
        )
        page.click("#practice-dialog button[type=submit]")
        page.wait_for_selector("#practice-dialog .practice-score")

    def practice_closed():
        page.click("#practice-close")
        page.wait_for_selector("#practice-dialog:not([open])", state="attached")

    yield "practice question", practice_question
    yield "practice feedback", practice_feedback
    yield "practice closed", practice_closed


def prep_screens(page, base: str):
    """Prep for a job (2026-11-16; the home page since 2026-11-17): the form, the box
    grown for a pasted posting, the posting as read, the prep sheet below the bar."""

    def prep_form():
        page.goto(base)
        forget_saved_sheets(page)
        page.wait_for_selector(".home-hero #prep-form")
        wide = page.viewport_size["width"] >= 940
        if page.is_visible("#saved-packs") != wide:
            raise AssertionError(f"Your prep sheets should show beside wide pages only ({wide})")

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
        page.wait_for_selector(
            "#prep-result .brief, #prep-lookup.warn, #prep-lookup.ask", timeout=30_000
        )
        if not page.query_selector("#prep-result .brief"):
            page.fill("#prep-website", "acme.example")
            page.click("#prep-button")
        page.wait_for_selector("#prep-result .brief", timeout=30_000)
        if "Data Analyst Intern" not in page.inner_text("#saved-packs-list"):
            raise AssertionError("the sheet is missing from Your prep sheets")
        if "The posting doesn't say:" not in page.inner_text("#prep-result .brief"):
            raise AssertionError("the sheet should name once what the posting doesn't state")
        wide = page.viewport_size["width"] >= 940
        if page.is_visible("#brief-outline") != wide:
            raise AssertionError(f"the section list should show only on wide screens ({wide})")
        if not page.title().endswith(" · FirmFinds") or "Data Analyst Intern" not in page.title():
            raise AssertionError(f"the browser tab should name the open sheet: {page.title()!r}")
        wait_until_free(page)

    yield "prep sheet", prep_pack

    yield from practice_screens(page)

    # "Download PDF" (2026-10-30): printing shows the sheet alone.
    yield "prep sheet as pdf", lambda: show_as_pdf(page)


def failures_in_plain_words(page, base: str) -> None:
    """A stream cut short, and a sleeping server's HTML page, explained to the reader."""
    page.goto(base)
    forget_saved_sheets(page)
    page.route(
        "**/api/prep/posting",
        lambda route: route.fulfill(status=502, content_type="text/html", body="<html>Bad</html>"),
    )
    page.fill("#prep-posting", posting_text())
    page.click("#prep-button")
    page.wait_for_selector("#prep-form .form-error:has-text('waking up')")
    page.unroute("**/api/prep/posting")
    step = {"phase": "start", "stage": "Searching the web", "failed": False}
    body = f"event: step\ndata: {json.dumps(step)}\n\n"
    page.route(
        "**/api/prep?*",
        lambda route: route.fulfill(status=200, content_type="text/event-stream", body=body),
    )
    page.click("#prep-button")
    # A selector, not a script: the page's security rules block scripts made from text.
    page.wait_for_selector(
        "#home-results .error-box:not([hidden]), #prep-lookup.warn, #prep-lookup.ask",
        timeout=30_000,
    )
    if not page.is_visible("#home-results .error-box"):
        page.fill("#prep-website", "acme.example")
        page.click("#prep-button")
    page.wait_for_selector("#home-results .error-box:has-text('dropped before')")
    page.unroute("**/api/prep?*")


def screens(page, base: str):
    """Each screen to check: (name, how to get there)."""
    yield "home page", lambda: open_home(page, base)

    def sign_in():
        page.goto(base)
        page.evaluate("document.querySelector('#sign-in-dialog').showModal()")
        page.evaluate("showView('sign-in')")

    yield "sign-in dialog", sign_in
    yield "create-account view", lambda: page.click("[data-view='sign-up']")

    yield from prep_screens(page, base)

    yield "your prep sheets", lambda: open_sheets_panel(page, base)
    yield "sheet from the list", lambda: open_sheet_from_panel(page)
    yield "menu jump list", lambda: open_jump_list(page)
    yield "jumped to a section", lambda: jump_to_section(page)
    yield "backup model note", lambda: show_backup_note(page)
    yield "settings", lambda: open_settings(page, base)
    yield "settings applied", lambda: apply_settings(page)
    yield "confirm deleting prep sheets", lambda: confirm_delete_sheets(page, base)
    yield "logo goes home, then to the top", lambda: home_link_scrolls_to_top(page, base)
    yield "searching paused", lambda: show_searching_paused(page, base)
    yield "about", lambda: open_about(page, base)
    yield "privacy and terms", lambda: open_legal(page, base)
    yield "old addresses go home", lambda: old_addresses_go_home(page, base)
    yield "failures in plain words", lambda: failures_in_plain_words(page, base)

    # Last: it replaces the page's sign-in with a stand-in for the rest of this size.
    yield "dashboard", lambda: show_dashboard(page, base)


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
                tappable = size.startswith("phone") and name != "prep sheet as pdf"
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
