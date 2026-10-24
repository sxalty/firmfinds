"""Check the web page at phone, tablet, and desktop sizes in a real browser.

    uv run --with playwright --with axe-playwright-python python -m evals.page_check

One-time setup: uv run --with playwright python -m playwright install firefox

Runs FirmFinds with the offline fakes (no API keys, no credits), opens it in headless
Firefox, and goes through each screen: the research form, the company search tab, the
sign-in and create-account views, a finished brief, and company results. For each it
reports sideways scrolling, tap targets smaller than 44 x 44 px (Apple's and Google's
minimum; links inside sentences are exempt), and accessibility problems found by axe,
the standard automated checker. Screenshots go to runs/page_check/.
"""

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
from firmfinds.services import Services
from firmfinds.web.app import create_app
from tests.fakes import FakeLLM, FakeSearch, site_result

# name -> (width, height, color scheme); dark mode is checked at phone size for contrast.
SIZES = {
    "phone": (390, 844, "light"),
    "phone-dark": (390, 844, "dark"),
    "tablet": (768, 1024, "light"),
    "desktop": (1280, 900, "light"),
}
MIN_TAP = 44
SHOTS = Path("runs/page_check")
CANDIDATES = [
    Candidate(name=name, website=site, employees="150", location="Minneapolis", source_ids=[1])
    for name, site in [("Calabrio", "calabrio.com"), ("Jamf", "jamf.com"), ("Code42", "code42.com")]
]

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
        "LOOKUPS_PER_HOUR_GUEST",
        "LOOKUPS_PER_HOUR_ALL_GUESTS",
    ):
        os.environ[setting] = "1000"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(
        fake_services, usage=Usage(MemoryStore(), lambda: None), sign_in=SignIn(None), salt="x"
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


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
        page.fill("#company", "Acme")
        page.fill("#website", "acme.example")
        page.click("#research-button")
        page.wait_for_selector(".brief", timeout=30_000)

    yield "finished brief", brief

    def companies():
        page.goto(base)
        page.click("#tab-discover")
        page.click("#discover-example")
        page.click("#discover-button")
        page.wait_for_selector(
            "#result:not([hidden]) li, #result:not([hidden]) article", timeout=30_000
        )

    yield "company results", companies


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
            for name, go_there in screens(page, base):
                go_there()
                page.wait_for_timeout(300)
                overflow = page.evaluate(OVERFLOW)
                small = page.evaluate(SMALL_TARGETS) if size.startswith("phone") else []
                axe = Axe().run(page).response["violations"]
                shot = SHOTS / f"{size}-{name.replace(' ', '-')}.png"
                page.screenshot(path=str(shot), full_page=True)
                found = (overflow > 0) + len(small) + len(axe)
                problems += found
                counts = f"sideways {overflow:3}px  small taps {len(small):2}  axe {len(axe)}"
                print(f"{size:10} {name:22} {counts}")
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
