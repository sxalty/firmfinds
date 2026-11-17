"""What makes the site read as finished: a Privacy and Terms page, a footer that reaches
them, a real page for a mistyped address, and an icon and link preview (2026-11-08)."""

import re
import struct

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web.app import TAG_TONES, create_app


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
    # The ?v= number goes up with a new icon: browsers keep tab icons long after a page changes.
    for icon in ("/static/favicon.svg?v=3", "/static/icon-512.png"):
        assert f'href="{icon}"' in page and client.get(icon).status_code == 200
    for tag in ('name="description"', 'property="og:title"', 'property="og:description"'):
        assert tag in page


@pytest.mark.parametrize("path", ["/", "/legal", "/no-such-page"])
def test_the_top_bar_shows_the_logo_named_for_screen_readers(client, path):
    page = client.get(path).text

    assert 'aria-label="FirmFinds"' in page
    assert '<use href="/static/logo.svg#logo"' in page
    logo = client.get("/static/logo.svg")
    assert logo.status_code == 200
    assert 'id="logo"' in logo.text and 'fill="currentColor"' in logo.text  # follows the theme


def test_about_explains_when_a_line_may_be_outdated(client):
    page = " ".join(client.get("/about").text.split())

    assert "More than 12 months old" in page
    assert "after 3 months or with no date" in page


def test_about_has_one_key_for_every_label_in_its_real_color(client):
    page = client.get("/about").text

    for label, tone in TAG_TONES.items():
        assert f'<dt><span class="tag {tone}">{label}</span></dt>' in page


def test_about_shows_an_example_of_the_change_marks(client):
    page = client.get("/about").text

    assert '<li class="change-added">' in page and '<li class="change-removed">' in page


def test_visited_links_cannot_outrank_a_menu_entrys_own_color(client):
    # Browsers hide visited styling from scripts, so this reads the rule itself.
    css = client.get("/static/style.css").text

    assert "a:where(:visited)" in css and "a:visited" not in css


def test_a_shared_link_shows_a_wide_preview_image(client):
    page = client.get("/").text
    image_address = re.search(r'property="og:image" content="https://firmfinds\.com(/[^"]+)"', page)

    assert image_address, "the page names no preview image on the site"
    image = client.get(image_address[1])
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    # A PNG states its width and height as two 4-byte numbers, starting at byte 16.
    assert struct.unpack(">II", image.content[16:24]) == (1200, 630)
    assert 'property="og:image:width" content="1200"' in page
    assert 'property="og:image:height" content="630"' in page
    assert 'name="twitter:card" content="summary_large_image"' in page


# ----- Addresses and what search engines read (2026-11-08) -----

CANONICAL = re.compile(r'rel="canonical" href="([^"]+)"')


@pytest.mark.parametrize(
    ("path", "title_part"),
    [
        ("/", "Free Company Research"),
        ("/companies", "Find Companies"),
        ("/jobs", "Find Remote Jobs"),
        ("/ask", "Ask Your Company Briefs"),
        ("/saved", "Saved"),
        ("/about", "About FirmFinds"),
        ("/legal", "Privacy and Terms"),
        ("/new", "A Cited Prep Sheet for Any Job"),
    ],
)
def test_each_page_has_its_own_title_and_names_its_real_address(client, path, title_part):
    page = client.get(path)

    assert page.status_code == 200
    assert title_part in re.search(r"<title>([^<]+)</title>", page.text).group(1)
    assert CANONICAL.findall(page.text) == [f"https://firmfinds.com{path}"]


@pytest.mark.parametrize("path", ["/", "/companies", "/jobs", "/about", "/legal"])
def test_public_pages_answer_head_requests_and_can_be_indexed(client, path):
    assert client.head(path).status_code == 200
    assert 'name="robots"' not in client.get(path).text


@pytest.mark.parametrize("path", ["/ask", "/saved", "/new"])
def test_pages_that_need_an_account_or_are_on_trial_stay_out_of_search(client, path):
    assert '<meta name="robots" content="noindex" />' in client.get(path).text
    assert path not in client.get("/sitemap.xml").text


def test_robots_keeps_crawlers_off_the_api_and_points_to_the_sitemap(client):
    robots = client.get("/robots.txt").text

    assert "Disallow: /api/" in robots
    assert "Sitemap: https://firmfinds.com/sitemap.xml" in robots


def test_the_sitemap_lists_only_the_real_public_addresses(client):
    answer = client.get("/sitemap.xml")

    assert answer.headers["content-type"].startswith("application/xml")
    listed = re.findall(r"<loc>https://firmfinds.com([^<]*)</loc>", answer.text)
    assert sorted(listed) == ["/", "/about", "/companies", "/jobs", "/legal"]


def test_search_engines_can_follow_links_to_each_tool(client):
    """Google finds pages through plain links, and the sitemap alone rarely earns a sitelink."""
    links = re.findall(r'<a\b[^>]*\bhref="([^"]+)"', client.get("/").text)

    assert {"/", "/companies", "/jobs", "/about"} <= set(links)


def test_the_sample_brief_has_no_page_of_its_own_but_comes_as_a_past_brief(client):
    """(2026-11-14): no separate page; guests' browsers keep it as a past brief."""
    assert client.get("/sample").status_code == 404

    sample = client.get("/api/sample-brief").json()

    assert sample["company"] == "AMD"
    assert "Financial transparency" in sample["html"] and sample["markdown"].startswith("# AMD")
    assert sample["saved_at"].startswith("2026-11-14T12:00")


def test_the_new_home_page_is_only_at_its_own_address(client):
    """Tried beside the old site (2026-11-17): the old pages don't change."""
    assert 'id="home-prep"' in client.get("/new").text
    for path in ("/", "/companies", "/about"):
        assert 'id="home-prep"' not in client.get(path).text


def test_the_old_prep_address_opens_the_new_home_page(client):
    """Prep for a job left the old site's tabs on 2026-11-17; old links still work."""
    answer = client.get("/prep", follow_redirects=False)

    assert answer.status_code == 302 and answer.headers["location"] == "/new"
    assert 'id="tab-prep"' not in client.get("/").text
