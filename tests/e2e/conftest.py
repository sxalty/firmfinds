"""End-to-end tests: a real browser using the real page and the real server.

Only what lies outside FirmFinds is fake: the AI, web search, job boards, and Supabase's
sign-in servers. Each test gets its own server, empty stores, and a fresh browser profile,
so tests can run in any order. Any script error on the page, or any attempt to reach the
outside world, fails the test that caused it.
"""

import base64
import hashlib
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from playwright.sync_api import BrowserContext, Page, Playwright, Route, expect

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.accounts.prep_packs import MemoryPacks
from firmfinds.accounts.saved_items import COMPANIES, JOBS, MemorySaved
from firmfinds.accounts.settings import MemorySettings
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.core.budget import Budget
from firmfinds.core.models import Candidate
from firmfinds.jobs.finder import Found
from firmfinds.jobs.sources import NotFound
from firmfinds.research.reports import MemoryReports
from firmfinds.research.run_stats import MemoryRunStats
from firmfinds.services import Services
from firmfinds.web.app import create_app
from tests.e2e.fake_supabase import AUTH_URL, PUBLISHABLE_KEY, FakeSupabase
from tests.e2e.firmfinds_page import FirmFinds
from tests.fakes import FakeLLM, FakeSearch, site_result
from tests.jobs.test_finder import job

INDEX_HTML = Path("firmfinds/web/static/index.html")
SCRIPT_CACHE = Path(".cache/e2e")
CANDIDATES = [
    Candidate(name=name, website=site, employees="150", location="Minneapolis", source_ids=[1])
    for name, site in [("Calabrio", "calabrio.com"), ("Jamf", "jamf.com")]
]

# A slow laptop must not fail a test; a real hang still fails within this limit.
expect.set_options(timeout=15_000)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    here = Path(__file__).parent
    for item in items:
        if here in item.path.parents:
            item.add_marker(pytest.mark.e2e)


@pytest.fixture(scope="session", autouse=True)
def browser_installed(playwright: Playwright, pytestconfig: pytest.Config) -> None:
    """Downloads the browser on first use, so a fresh clone needs only `uv run pytest`."""
    names = pytestconfig.getoption("--browser") or ["chromium"]
    for name in names:
        if not Path(getattr(playwright, name).executable_path).exists():
            subprocess.run([sys.executable, "-m", "playwright", "install", name], check=True)


@pytest.fixture(scope="session")
def supabase_script() -> bytes:
    """The exact Supabase script the page pins, kept on disk after the first download."""
    html = INDEX_HTML.read_text()
    url = re.search(r'src="(https://cdn\.jsdelivr\.net/[^"]+)"', html).group(1)
    integrity = re.search(r'integrity="sha384-([^"]+)"', html).group(1)
    cached = SCRIPT_CACHE / url.rsplit("/npm/", 1)[1].replace("/", "_")
    if not cached.exists():
        request = urllib.request.Request(url, headers={"User-Agent": "firmfinds-tests"})
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(body)
    body = cached.read_bytes()
    assert base64.b64encode(hashlib.sha384(body).digest()).decode() == integrity
    return body


def _found_jobs(criteria) -> Found:
    return Found([job("Graduate Data Analyst")], "Himalayas", "https://himalayas.app")


@dataclass
class Site:
    """One running FirmFinds and everything it remembers, for tests to set up and inspect."""

    llm: Any = field(default_factory=lambda: FakeLLM(discovery_candidates=CANDIDATES))
    search: Any = field(default_factory=FakeSearch)
    website_check: str | Callable[[str | None], str] = "confirmed"  # or by company name
    fail_with: Exception | None = None
    find_jobs: Callable = _found_jobs
    credits_left: Callable[[], int | None] = lambda: None
    admins: set[str] = field(default_factory=set)
    auth: FakeSupabase = field(default_factory=FakeSupabase)
    briefs: MemoryBriefs = field(default_factory=MemoryBriefs)
    reports: MemoryReports = field(default_factory=MemoryReports)
    run_stats: MemoryRunStats = field(default_factory=MemoryRunStats)
    saved_jobs: MemorySaved = field(default_factory=lambda: MemorySaved(JOBS))
    saved_companies: MemorySaved = field(default_factory=lambda: MemorySaved(COMPANIES))
    preferences: MemorySettings = field(default_factory=MemorySettings)
    packs: MemoryPacks = field(default_factory=MemoryPacks)
    # What Prep for a job reads: careers boards' answers and web pages, by address. Any
    # other address isn't there (404), so nothing leaves this laptop.
    job_boards: dict[str, Any] = field(default_factory=dict)
    job_pages: dict[str, str] = field(default_factory=dict)
    usage: Usage | None = None
    url: str = ""

    def website_status(self, name: str | None) -> str:
        return self.website_check(name) if callable(self.website_check) else self.website_check

    def uses(self, kind: str = "research") -> int:
        return sum(row["kind"] == kind for row in self.usage.store.rows)

    def job_board(self, url: str, body: dict | None = None) -> Any:
        if url not in self.job_boards:
            raise NotFound(url)
        return self.job_boards[url]

    def job_page(self, url: str) -> tuple[str, str]:
        if url not in self.job_pages:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)  # type: ignore[arg-type]
        return url, self.job_pages[url]


def _serve(site: Site, runs_dir: Path) -> uvicorn.Server:
    def make_services(label, budget, log):
        if site.fail_with:
            raise site.fail_with
        log.runs_dir = runs_dir
        return Services(
            search=site.search,
            llm=site.llm,
            budget=budget or Budget(),
            log=log,
            check_site=lambda url, name: site_result(url, site.website_status(name)),
        )

    site.usage = Usage(MemoryStore(), lambda: site.credits_left())
    app = create_app(
        make_services,
        usage=site.usage,
        sign_in=SignIn(AUTH_URL, key_for_token=lambda token: site.auth.public_key),
        salt="e2e-salt",
        find_jobs=lambda criteria: site.find_jobs(criteria),
        briefs=site.briefs,
        run_stats=site.run_stats,
        admin_user_ids=site.admins,
        reports=site.reports,
        preferences=site.preferences,
        saved_jobs=site.saved_jobs,
        saved_companies=site.saved_companies,
        prep_packs=site.packs,
        job_boards=site.job_board,
        job_pages=site.job_page,
    )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    site.url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(
        uvicorn.Config(
            app, host="127.0.0.1", port=port, log_level="error", timeout_graceful_shutdown=1
        )
    )
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.01)
    return server


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Site]:
    monkeypatch.setenv("SUPABASE_URL", AUTH_URL)
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", PUBLISHABLE_KEY)
    running = Site()
    server = _serve(running, tmp_path / "runs")
    yield running
    server.should_exit = True


@dataclass
class Guards:
    """What went wrong in the browser during a test."""

    script_errors: list[str] = field(default_factory=list)
    outside_requests: list[str] = field(default_factory=list)

    def check(self) -> None:
        assert not self.script_errors, f"script errors on the page: {self.script_errors}"
        assert not self.outside_requests, f"reached the outside: {self.outside_requests}"


@pytest.fixture
def guards(monkeypatch: pytest.MonkeyPatch) -> Iterator[Guards]:
    found = Guards()
    real_getaddrinfo = socket.getaddrinfo

    def only_this_laptop(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else str(host or "")
        if name not in ("127.0.0.1", "localhost", ""):
            found.outside_requests.append(f"server: {name}")
            raise OSError(f"end-to-end tests stay on this laptop, not {name}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", only_this_laptop)
    yield found
    found.check()


@pytest.fixture
def guard(site: Site, supabase_script: bytes, guards: Guards) -> Callable[[BrowserContext], None]:
    """Sets a browser profile up: sign-in is faked, and nothing else may leave this laptop."""

    def outside(route: Route) -> None:
        url = route.request.url
        if url.startswith(AUTH_URL):
            site.auth.handle(route)
        elif url.startswith("https://cdn.jsdelivr.net/"):
            route.fulfill(
                body=supabase_script,
                headers={
                    "Content-Type": "text/javascript",
                    "Access-Control-Allow-Origin": "*",
                },
            )
        else:
            guards.outside_requests.append(url)
            route.abort()

    def apply(context: BrowserContext) -> None:
        context.route(re.compile(r"^https?://(?!127\.0\.0\.1)"), outside)
        context.on("weberror", lambda error: guards.script_errors.append(str(error.error)))

    return apply


@pytest.fixture
def app(context: BrowserContext, page: Page, site: Site, guard: Callable) -> FirmFinds:
    guard(context)
    return FirmFinds(page, site)


@pytest.fixture
def second_device(new_context: Callable, site: Site, guard: Callable) -> Callable[[], FirmFinds]:
    """Opens FirmFinds in another browser profile: another device, or another person."""

    def open_device() -> FirmFinds:
        context = new_context()
        guard(context)
        return FirmFinds(context.new_page(), site)

    return open_device
