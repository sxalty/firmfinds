"""What every response tells the browser, and what the server accepts (pentest,
2026-10-31): a strict Content-Security-Policy (so even a slip in the brief's HTML can't
run script), no framing, no MIME sniffing, no API docs for visitors, no cross-site reads,
and no request body large enough to fill the server's memory."""

import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web.app import STATIC_DIR, create_app
from tests.security.harness import services_factory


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
    assert csp["script-src"].split() == ["'self'", "https://cdn.jsdelivr.net"]


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_the_api_docs_are_not_served(client, path):
    assert client.get(path).status_code == 404


def test_other_sites_cannot_read_the_api(client):
    origin = {"Origin": "https://evil.example"}

    preflight = client.options(
        "/api/briefs",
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
        "/api/report",
        content=b'{"note": "' + b"x" * 2_000_000 + b'"}',
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 413


def test_a_huge_body_without_a_stated_length_is_refused_too(client):
    def chunks():
        for _ in range(40):
            yield b"x" * 50_000

    response = client.post(
        "/api/report", content=chunks(), headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 413


def test_ordinary_bodies_still_work(client):
    response = client.post(
        "/api/report",
        json={"company": "Acme", "line": "Revenue was $5", "reason": "wrong", "note": ""},
    )

    assert response.status_code == 200
