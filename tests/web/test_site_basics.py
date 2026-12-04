"""What makes the site read as finished: a Privacy and Terms page, a footer that reaches
them, a real page for a mistyped address, and an icon and link preview."""

import re
import struct
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.research.graph import PROFILE_PATHS
from firmfinds.web.app import create_app
from firmfinds.web.sheet_html import TAG_TONES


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


@pytest.mark.parametrize("path", ["/", "/settings", "/legal", "/no-such-page"])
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
    page = client.get("/").text
    assert "email-link" not in page
    scripts = re.findall(r'src="(/static/[\w-]+\.js)"', page)
    assert "/static/accounts.js" in scripts  # where signing in is
    for script in scripts:
        assert "signInWithOtp" not in client.get(script).text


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
    for icon in ("/static/favicon.svg?v=5", "/apple-touch-icon.png?v=6"):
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
    assert "former CEO" in page
    assert "Market caps" not in page  # not marked or shown


def test_about_names_the_pages_read_and_the_pdf_name_as_the_code_does(client):
    page = " ".join(client.get("/about").text.split())
    prep = Path("firmfinds/web/static/prep.js").read_text()

    assert PROFILE_PATHS == ("", "about")
    assert "then the company's homepage and about page." in page
    assert "downloadButton(`${pack.company}_${pack.role" in prep
    assert "named after the company and role." in page


def test_about_has_one_key_for_every_label_in_its_real_color(client):
    page = client.get("/about").text

    for label, tone in TAG_TONES.items():
        assert f'<dt><span class="tag {tone}">{label}</span></dt>' in page


@pytest.mark.parametrize("path", ["/", "/about", "/legal", "/settings", "/no-such-page"])
def test_screen_reader_labels_sit_on_elements_that_can_carry_them(client, path):
    """Screen readers skip aria-label on a plain div or span: it needs a role."""
    for tag in re.findall(r"<(?:div|span)\b[^>]*>", client.get(path).text):
        assert "aria-label=" not in tag or "role=" in tag, tag


def test_visited_links_cannot_outrank_a_menu_entrys_own_color(client):
    # Browsers hide visited styling from scripts, so this reads the rule itself.
    css = client.get("/static/style.css").text

    assert "a:where(:visited)" in css and "a:visited" not in css


def test_a_shared_link_shows_a_wide_preview_image(client):
    page = client.get("/").text
    image_address = re.search(r'property="og:image" content="https://firmfinds\.com(/[^"]+)"', page)

    assert image_address, "the page names no preview image on the site"
    # Chat apps keep a preview image by its address, so a new picture needs a new ?v= number
    # (Discord kept showing the old one).
    assert re.search(r"\?v=\d+$", image_address[1])
    image = client.get(image_address[1])
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    # A PNG states its width and height as two 4-byte numbers, starting at byte 16.
    assert struct.unpack(">II", image.content[16:24]) == (1200, 630)
    assert 'property="og:image:width" content="1200"' in page
    assert 'property="og:image:height" content="630"' in page
    assert 'name="twitter:card" content="summary_large_image"' in page


def test_the_home_screen_icon_is_the_size_phones_ask_for(client):
    # Apple's home-screen size, square and without see-through corners (iOS rounds them).
    for address in ("/apple-touch-icon.png", "/apple-touch-icon.png?v=6"):
        icon = client.get(address)
        assert icon.headers["content-type"] == "image/png"
        assert struct.unpack(">II", icon.content[16:24]) == (180, 180)
        assert icon.content[25] == 2  # PNG color type 2: red, green, blue, no transparency


def test_the_phone_address_bar_takes_the_top_bars_color_in_each_theme(client):
    page = client.get("/").text
    css = client.get("/static/style.css").text
    script = client.get("/static/display-settings.js").text
    surfaces = re.findall(r"--surface: (#[0-9a-f]{6});", css)  # light, then dark (written twice)
    light, dark = surfaces[0], surfaces[1]

    assert f'name="theme-color" content="{light}" media="(prefers-color-scheme: light)"' in page
    assert f'name="theme-color" content="{dark}" media="(prefers-color-scheme: dark)"' in page
    # A theme chosen in Settings paints the bar from the same two colors.
    assert f'light: "{light}", dark: "{dark}"' in script


# ----- Addresses and what search engines read -----

CANONICAL = re.compile(r'rel="canonical" href="([^"]+)"')


@pytest.mark.parametrize(
    ("path", "title_part"),
    [
        ("/", "A Cited Prep Sheet for Any Job"),
        ("/settings", "Settings"),
        ("/about", "About FirmFinds"),
        ("/legal", "Privacy and Terms"),
    ],
)
def test_each_page_has_its_own_title_and_names_its_real_address(client, path, title_part):
    page = client.get(path)

    assert page.status_code == 200
    assert title_part in re.search(r"<title>([^<]+)</title>", page.text).group(1)
    assert CANONICAL.findall(page.text) == [f"https://firmfinds.com{path}"]


@pytest.mark.parametrize("path", ["/", "/about", "/legal"])
def test_a_shared_link_previews_the_page_it_opens(client, path):
    page = client.get(path).text
    title = re.search(r"<title>([^<]+)</title>", page)[1]
    description = re.search(r'name="description"\s+content="([^"]+)"', page)[1]

    assert re.search(r'property="og:title" content="([^"]+)"', page)[1] == title
    assert re.search(r'property="og:description"\s+content="([^"]+)"', page)[1] == description


@pytest.mark.parametrize("path", ["/", "/about", "/legal"])
def test_search_results_show_each_pages_whole_title_and_description(client, path):
    """Bing flagged the home page's 169-character description: search results
    cut titles past about 60 characters and descriptions past 160."""
    page = client.get(path).text

    assert len(re.search(r"<title>([^<]+)</title>", page)[1]) <= 60
    assert len(re.search(r'name="description"\s+content="([^"]+)"', page)[1]) <= 160


@pytest.mark.parametrize("path", ["/", "/about", "/legal"])
def test_each_page_has_one_main_heading_for_search_engines(client, path):
    """Bing flagged three h1 tags a page: the logo, the page's own title, and
    the Settings view that every page carries, which counts even while hidden."""
    assert client.get(path).text.count("<h1") == 1


@pytest.mark.parametrize("path", ["/", "/about", "/legal"])
def test_public_pages_answer_head_requests_and_can_be_indexed(client, path):
    assert client.head(path).status_code == 200
    assert 'name="robots"' not in client.get(path).text


@pytest.mark.parametrize(
    "path",
    [
        "/favicon.ico",
        "/apple-touch-icon.png",
        "/health",
        "/robots.txt",
        "/sitemap.xml",
        "/.well-known/security.txt",
    ],
)
def test_files_machines_ask_for_answer_head_requests_too(client, path):
    """Link checkers and uptime monitors ask with HEAD."""
    assert client.head(path).status_code == 200


@pytest.mark.parametrize("path", ["/settings", "/sign-in", "/create-account"])
def test_personal_pages_stay_out_of_search(client, path):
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
    assert sorted(listed) == ["/", "/about", "/legal"]


@pytest.mark.parametrize("path", ["/new", "/prep", "/companies", "/jobs", "/ask", "/saved"])
def test_the_old_sites_addresses_open_the_home_page(client, path):
    """/new was the home page's trial address. Old links still work."""
    answer = client.get(path, follow_redirects=False)

    assert answer.status_code == 301 and answer.headers["location"] == "/"


def test_only_the_home_page_has_the_prep_box(client):
    home = client.get("/").text

    assert 'id="home-prep"' in home
    for path in ("/about", "/legal"):
        assert 'id="home-prep"' not in client.get(path).text


@pytest.mark.parametrize("name", ["confirm-signup", "reset-password"])
def test_the_account_emails_keep_supabases_link_and_show_the_logo(client, name):
    """docs/emails/ is pasted into Supabase: its placeholders must survive
    formatting, and the logo it shows must be on the site."""
    email = (Path("docs/emails") / f"{name}.html").read_text()

    assert email.count('href="{{ .ConfirmationURL }}"') == 2  # the button and the plain link
    assert "{{ .Email }}" in email and 'alt="FirmFinds"' in email
    logo = "https://firmfinds.com/static/email-logo.png"
    assert logo in email
    assert client.get(logo.removeprefix("https://firmfinds.com")).status_code == 200
