"""Checks on the page's HTML and CSS that keep it usable on phones and with screen
readers, without a browser. The full check in a real browser at phone, tablet, and
desktop sizes is evals/page_check.py."""

import re
from html.parser import HTMLParser

import pytest

from firmfinds.web.pages import STATIC_DIR

PAGE = (STATIC_DIR / "index.html").read_text()
CSS = (STATIC_DIR / "style.css").read_text()
# Every script the page loads from this site.
SCRIPT = "".join(
    (STATIC_DIR / name).read_text() for name in re.findall(r'src="/static/([\w-]+\.js)"', PAGE)
)


class Elements(HTMLParser):
    """Collects each element with its attributes and the text inside it."""

    def __init__(self):
        super().__init__()
        self.found: list[dict] = []
        self.open: list[dict] = []

    def handle_starttag(self, tag, attrs):
        element = {"tag": tag, **{k: v or "" for k, v in attrs}, "text": ""}
        self.found.append(element)
        if tag not in ("input", "meta", "link", "br", "img"):
            self.open.append(element)

    def handle_endtag(self, tag):
        while self.open and self.open.pop()["tag"] != tag:
            pass

    def handle_data(self, data):
        for element in self.open:
            element["text"] += data


def elements(tag: str) -> list[dict]:
    parser = Elements()
    parser.feed(PAGE)
    return [element for element in parser.found if element["tag"] == tag]


def test_every_field_has_a_label():
    labelled = {label["for"] for label in elements("label")}
    # Hidden inputs carry values for the page itself; nobody sees or fills them.
    fields = [f for f in elements("input") if f.get("type") != "hidden"] + elements("select")

    unlabelled = [f["id"] for f in fields if f["id"] not in labelled and not f.get("aria-label")]

    assert unlabelled == []


def test_every_button_says_what_it_does():
    nameless = [b for b in elements("button") if not (b["text"].strip() or b.get("aria-label"))]

    assert nameless == []


def test_the_page_sets_its_language_and_fits_the_phone_screen():
    assert '<html lang="en">' in PAGE
    assert 'name="viewport" content="width=device-width, initial-scale=1"' in PAGE


def test_keyboard_users_can_skip_to_the_form():
    assert 'class="skip-link" href="#main"' in PAGE
    assert '<main id="main"' in PAGE


def test_buttons_and_menus_are_at_least_44_pixels_tall():
    assert re.search(r"button,\s*\.button\s*\{[^}]*min-height: 44px;", CSS)


# ----- Colour contrast (WCAG AA: 4.5 to 1 for normal text) -----


def colours(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z-]+): (#[0-9a-f]{6});", block))


LIGHT = colours(CSS.split("@media (prefers-color-scheme: dark)")[0])
DARK = LIGHT | colours(CSS.split("@media (prefers-color-scheme: dark)")[1].split("}")[0])
# (text colour, background) pairs the page actually uses.
PAIRS = [
    ("text", "bg"),
    ("text", "surface"),
    ("muted", "bg"),
    ("muted", "surface"),
    ("accent", "surface"),
    ("accent", "bg"),
    ("accent-text", "accent"),
    ("ok-text", "ok-bg"),
    ("warn-text", "warn-bg"),
    ("error-text", "error-bg"),
]


def luminance(hex_colour: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(first: str, second: str) -> float:
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize(("text", "background"), PAIRS)
def test_text_is_readable_against_its_background(scheme, text, background):
    palette = LIGHT if scheme == "light" else DARK

    assert contrast(palette[text], palette[background]) >= 4.5


def test_every_request_says_who_is_signed_in():
    # Regression: website lookups went without the sign-in, so a signed-in
    # reader's lookups counted in the guests' limits. The settings request is public and
    # comes before sign-in.
    calls = re.findall(r"fetch\(([^;]*?)\);", SCRIPT, re.DOTALL)
    unsigned = [call.split(",")[0] for call in calls if "signedInHeaders" not in call]

    assert len(calls) > len(unsigned) > 0
    assert unsigned == ['"/api/settings")).json(']


def test_about_and_privacy_name_the_number_of_sheets_a_browser_keeps():
    """A guest's browser keeps only the newest sheets (prep.js, MAX_PACKS); the pages that
    say what's stored give the same number."""
    kept = re.search(r"const MAX_PACKS = (\d+);", (STATIC_DIR / "prep.js").read_text())[1]
    for name in ("about.html", "legal.html"):
        text = " ".join((STATIC_DIR / name).read_text().split())
        assert f"your newest {kept} prep sheets" in text, name
