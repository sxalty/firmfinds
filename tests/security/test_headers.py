"""What every response tells the browser, and what the server accepts (pentest,
2026-10-31): a strict Content-Security-Policy (so even a slip in the brief's HTML can't
run script), no framing, no MIME sniffing, no API docs for visitors, no cross-site reads,
and no request body large enough to fill the server's memory."""

import asyncio
import json
import re
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from html.parser import HTMLParser

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web.app import create_app
from firmfinds.web.pages import FROM_ANOTHER_SITE, MAX_BODY_BYTES, STATIC_DIR, TOO_LARGE, BodyLimit
from tests.fakes import posting_text
from tests.security.harness import services_factory


def run_alone(coroutine: Coroutine) -> None:
    """asyncio.run on its own thread: the browser tests keep an event loop running on the
    main thread for the whole test session, and asyncio.run refuses to start inside one."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, coroutine).result()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.example")
    app = create_app(
        services_factory(tmp_path),
        usage=Usage(MemoryStore(), lambda: None),
        sign_in=SignIn(None),
        salt="s",
    )
    return TestClient(app)


def policy(response) -> dict[str, str]:
    """The Content-Security-Policy as {directive: sources}."""
    header = response.headers.get("content-security-policy", "")
    parts = (part.strip().split(maxsplit=1) for part in header.split(";") if part.strip())
    return {part[0]: part[1] if len(part) > 1 else "" for part in parts}


@pytest.mark.parametrize("path", ["/", "/static/app.js", "/api/limits", "/health", "/nothing"])
def test_every_response_carries_the_security_headers(client, path):
    response = client.get(path)

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert response.headers["strict-transport-security"].startswith("max-age=31536000")
    assert "camera=()" in response.headers["permissions-policy"]
    # The microphone only for the site itself, to speak a practice answer (2026-11-19).
    assert "microphone=(self)" in response.headers["permissions-policy"]
    csp = policy(response)
    assert csp["default-src"] == "'self'"
    assert csp["frame-ancestors"] == "'none'"
    assert csp["object-src"] == "'none'"
    assert csp["base-uri"] == "'none'"
    assert "unsafe-inline" not in csp["script-src"] and "unsafe-eval" not in csp["script-src"]
    assert "unsafe-inline" not in csp.get("style-src", "")


def test_the_page_may_talk_only_to_itself_and_its_supabase_project(client):
    csp = policy(client.get("/"))

    assert csp["connect-src"].split() == ["'self'", "https://project.supabase.example"]


def test_only_the_pinned_script_may_load_from_another_site(client):
    """Naming the whole CDN let every package on it run, so HTML that slipped into the
    page could still load a script of its choice (security cycle, 2026-11-09: checked in
    Chromium and Firefox). The policy names the exact files index.html loads."""
    external = [s["src"] for s in page_parts().scripts if (s.get("src") or "").startswith("http")]

    sources = policy(client.get("/"))["script-src"].split()

    assert external and sources == ["'self'", *external]
    assert all(source.endswith(".js") for source in external)


@pytest.mark.parametrize(
    "path",
    [
        "/api/prep?posting=x&company=Acme&website=acme.example",
        "/api/website?company=Acme",
        "/api/limits",
    ],
)
def test_a_request_another_website_made_the_browser_send_is_refused(client, path):
    """Another site could make a visitor's browser start a run (an image or a link is
    enough), spending that visitor's uses and the shared credits from many addresses
    (security cycle, 2026-11-09). Browsers label such requests."""
    response = client.get(path, headers={"Sec-Fetch-Site": "cross-site"})

    assert response.status_code == 403
    assert response.json() == {"error": FROM_ANOTHER_SITE}
    assert client.app.state.server.usage.store.rows == []
    assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("site", ["same-origin", "same-site", "none", None])
def test_the_pages_own_requests_and_typed_addresses_still_work(client, site):
    headers = {"Sec-Fetch-Site": site} if site else {}

    assert client.get("/api/limits", headers=headers).status_code == 200


@pytest.mark.parametrize("path", ["/", "/about", "/static/app.js", "/health"])
def test_links_from_other_websites_still_open_pages(client, path):
    """Search results, emails and shared links all arrive as cross-site requests."""
    assert client.get(path, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


@pytest.mark.parametrize(
    "path", ["/api/limits", "/api/settings", "/api/prep-packs", "/api/nothing"]
)
def test_api_answers_are_never_kept_by_a_browser_or_a_cache(client, path):
    assert client.get(path).headers["cache-control"] == "no-store"


def test_security_txt_says_where_to_report_a_problem(client):
    """RFC 9116: a contact and an expiry date, at a well-known address."""
    response = client.get("/.well-known/security.txt")
    fields = dict(line.split(": ", 1) for line in response.text.splitlines())

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert fields["Contact"] == "mailto:hello@firmfinds.com"
    assert fields["Canonical"] == "https://firmfinds.com/.well-known/security.txt"
    assert datetime.fromisoformat(fields["Expires"]).tzinfo is not None


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_the_api_docs_are_not_served(client, path):
    assert client.get(path).status_code == 404


def test_other_sites_cannot_read_the_api(client):
    origin = {"Origin": "https://evil.example"}

    preflight = client.options(
        "/api/prep-packs",
        headers=origin
        | {
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    plain = client.get("/api/limits", headers=origin)

    assert "access-control-allow-origin" not in preflight.headers
    assert "access-control-allow-origin" not in plain.headers


class PageParts(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[dict[str, str | None]] = []
        self.inline_scripts = 0
        self.inline_attributes: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        found = dict(attrs)
        if tag == "script":
            self.scripts.append(found)
            self._in_script = "src" not in found
        self.inline_attributes += [n for n in found if n.startswith("on") or n == "style"]

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline_scripts += 1

    def handle_endtag(self, tag):
        self._in_script = False


def page_parts() -> PageParts:
    parts = PageParts()
    parts.feed((STATIC_DIR / "index.html").read_text())
    return parts


def test_scripts_from_other_sites_are_pinned_by_their_hash():
    """A changed file on the CDN (a hacked account, a hijacked package) must not run: the
    browser refuses a script whose contents don't match its integrity hash."""
    external = [s for s in page_parts().scripts if (s.get("src") or "").startswith("http")]

    assert external
    for script in external:
        assert re.fullmatch(r"sha384-[A-Za-z0-9+/]{64}", script.get("integrity") or ""), script
        assert script.get("crossorigin") == "anonymous"
        assert re.search(r"@\d+\.\d+\.\d+/", script["src"] or ""), "pin an exact version"


def test_the_page_needs_no_inline_script_or_style():
    """What lets the policy above forbid inline script and style."""
    parts = page_parts()

    assert parts.inline_scripts == 0
    assert parts.inline_attributes == []


def test_a_huge_request_body_is_refused_before_it_is_read(client):
    response = client.post(
        "/api/prep/posting",
        content=b'{"text": "' + b"x" * 2_000_000 + b'"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413


def test_a_huge_body_without_a_stated_length_is_refused_too(client):
    def chunks():
        for _ in range(40):
            yield b"x" * 50_000

    response = client.post(
        "/api/prep/posting", content=chunks(), headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 413


def test_ordinary_bodies_still_work(client):
    response = client.post("/api/prep/posting", json={"text": posting_text()})

    assert response.status_code == 200


# ----- The upload limit, spoken to directly -----
#
# The test client above joins a body's pieces into one before sending, so only these reach
# the code that adds pieces up.


def through_body_limit(pieces: list[bytes], headers: list[tuple[bytes, bytes]] | None = None):
    """Sends a body through BodyLimit; returns what the app read and what the client got."""
    read: list[bytes] = []
    sent: list[dict] = []
    waiting = [
        {"type": "http.request", "body": piece, "more_body": number < len(pieces) - 1}
        for number, piece in enumerate(pieces)
    ]

    async def receive():
        return waiting.pop(0)

    async def send(message):
        sent.append(message)

    async def reads_everything(scope, receive, send):
        while True:
            message = await receive()
            read.append(message["body"])
            if not message["more_body"]:
                return

    scope = {"type": "http", "headers": headers or []}
    run_alone(BodyLimit(reads_everything)(scope, receive, send))
    return read, sent


def test_pieces_each_under_the_limit_are_refused_once_they_add_up_over_it():
    piece = b"x" * (MAX_BODY_BYTES // 2)

    with pytest.raises(HTTPException) as refused:
        through_body_limit([piece, piece, b"x"])

    assert (refused.value.status_code, refused.value.detail) == (413, TOO_LARGE)


def test_pieces_adding_up_to_exactly_the_limit_are_read():
    half = b"x" * (MAX_BODY_BYTES // 2)

    read, sent = through_body_limit([half, half])

    assert read == [half, half] and sent == []


def test_a_stated_length_of_exactly_the_limit_is_read():
    read, _ = through_body_limit([b"{}"], [(b"content-length", str(MAX_BODY_BYTES).encode())])

    assert read == [b"{}"]


@pytest.mark.parametrize("stated", [str(MAX_BODY_BYTES + 1).encode(), b"12x", b"-1"])
def test_a_stated_length_over_the_limit_or_not_a_number_is_refused_unread(stated):
    read, sent = through_body_limit([b"{}"], [(b"content-length", stated)])

    assert read == []
    assert sent[0]["status"] == 413 and json.loads(sent[1]["body"]) == {"error": TOO_LARGE}


def test_anything_but_a_web_request_passes_through_untouched():
    seen = []

    async def app(*arguments):
        seen.append(arguments)

    arguments = ({"type": "lifespan"}, object(), object())
    run_alone(BodyLimit(app)(*arguments))

    assert seen == [arguments]
