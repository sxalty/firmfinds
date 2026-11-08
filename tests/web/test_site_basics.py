"""What makes the site read as finished: a Privacy and Terms page, a footer that reaches
them, a real page for a mistyped address, and an icon and link preview (2026-11-08)."""

import re

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web.app import create_app


@pytest.fixture
def client() -> TestClient:
    return TestClient(
        create_app(
            lambda *_: None,
            usage=Usage(MemoryStore(), lambda: None),
            sign_in=SignIn(None),
            salt="test-salt",
        )
    )


@pytest.mark.parametrize("path", ["/", "/saved", "/legal", "/no-such-page"])
def test_every_screen_links_to_privacy_and_terms_and_the_contact(client, path):
    page = client.get(path).text

    for expected in (
        'href="/legal"',
        'href="mailto:hello@firmfinds.com"',
        "Built at the University of Illinois.",
    ):
        assert expected in page


def test_privacy_and_terms_are_one_page(client):
    response = client.get("/legal")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert '<h2 id="privacy">Privacy</h2>' in response.text
    assert '<h2 id="terms">Terms</h2>' in response.text


def test_creating_an_account_shows_what_it_agrees_to_beside_the_button(client):
    page = client.get("/").text
    notice = page.index("By creating an account, you agree to the")

    assert page.index('href="/legal"', notice) < page.index(">Create account</button>", notice)


def test_the_create_account_form_is_the_only_way_to_join(client):
    # A sign-in link would make an account without showing what it agrees to.
    assert "email-link" not in client.get("/").text
    assert "signInWithOtp" not in client.get("/static/app.js").text


def test_privacy_covers_what_readers_and_the_rules_expect(client):
    page = client.get("/legal").text

    for heading in (
        "What we collect",
        "Why we use it",
        "Who receives it",
        "How long we keep it",
        "Your choices and rights",
        "Online tracking and Do Not Track",
        "Changes to this policy",
    ):
        assert f"<h3>{heading}</h3>" in page
    assert "Effective " in page


def test_the_legal_page_says_what_happens_without_hedging(client):
    # Regulators name these words as the ones that hide what a site does (WP260, para 12).
    words = re.sub(r"<[^>]+>", " ", client.get("/legal").text)

    assert not re.findall(r"\b(may|might|some|often|possible)\b", words, re.IGNORECASE)


@pytest.mark.parametrize("path", ["/no-such-page", "/about/nothing"])
def test_a_mistyped_address_gets_a_page_with_a_way_home(client, path):
    response = client.get(path)

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert "We can't find that page" in response.text and 'href="/"' in response.text
    assert "Content-Security-Policy" in response.headers


@pytest.mark.parametrize("path", ["/api/no-such-call", "/static/no-such-file.js"])
def test_the_pages_own_calls_still_get_a_plain_error(client, path):
    response = client.get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_the_site_has_an_icon_and_a_link_preview(client):
    page = client.get("/").text

    assert client.get("/favicon.ico").status_code == 200
    for icon in ("/static/favicon.svg", "/static/icon-512.png"):
        assert f'href="{icon}"' in page and client.get(icon).status_code == 200
    for tag in ('name="description"', 'property="og:title"', 'property="og:description"'):
        assert tag in page
