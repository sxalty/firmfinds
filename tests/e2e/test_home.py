"""The home page (2026-11-17; tried at /new, at / since the old tools were removed): the
same top bar, menu, colors and fonts as the rest of the site, with the headline and one big
bar in a raised box on a dotted band, and the prep sheet right below the band (2026-11-18).
The bar is Prep for a job's own box, moved into the page while it shows."""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.firmfinds_page import FirmFinds, eventually
from tests.e2e.test_prep import DISCORD_LINK, with_discord
from tests.fakes import posting_text

SIDEWAYS_SCROLL = "document.documentElement.scrollWidth - document.documentElement.clientWidth"
HEADLINE = "Paste a job. Get a cited prep sheet in two minutes."


@pytest.fixture
def phone(app: FirmFinds) -> FirmFinds:
    app.page.set_viewport_size({"width": 390, "height": 844})
    return app


def home_bar(app: FirmFinds):
    return app.page.locator(".home-hero").get_by_label("The job")


def test_the_home_page_keeps_the_top_bar_and_menu_and_leads_with_the_big_bar(app: FirmFinds):
    app.open("/")

    expect(app.page.get_by_role("heading", name=HEADLINE)).to_be_visible()
    expect(home_bar(app)).to_be_visible()
    # Fewer words (2026-11-18): no line under the headline, promises, hints or uses line.
    hero = app.page.locator(".home-hero")
    for gone in ("A link from a company's", "Every fact links to its source", "Takes about"):
        expect(hero.get_by_text(gone)).to_have_count(0)
    expect(app.uses_line).to_be_hidden()  # 3 of 3 left: nothing worth saying yet
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(app.open_menu().get_by_role("link", name="Settings")).to_be_visible()
    app.page.keyboard.press("Escape")
    expect(app.page.get_by_role("complementary").locator("visible=true")).to_have_count(1)
    expect(app.prep_packs).to_contain_text("Prep sheets you build appear here.")


def test_the_old_tools_are_gone(app: FirmFinds):
    """2026-11-17: the four old tools are kept on the archive/old-tools branch only."""
    app.open("/")

    expect(app.page.get_by_role("tab")).to_have_count(0)
    for tool in ("Research a company", "Find companies", "Find jobs", "Ask your briefs"):
        expect(app.page.get_by_text(tool, exact=True)).to_have_count(0)


def test_the_button_sits_inside_the_bar_at_a_normal_size(app: FirmFinds):
    """The owner's picture (2026-11-17): a big bar with its button inside, not a tall slab."""
    app.open("/")
    bar = app.page.locator(".home-hero .prep-bar").bounding_box()
    button = app.button("Build prep sheet").bounding_box()

    assert bar and button and bar["height"] >= 72
    assert button["height"] <= 50 and button["width"] <= 200  # slimmed, the owner 2026-11-18
    assert bar["x"] < button["x"] and button["x"] + button["width"] < bar["x"] + bar["width"]
    assert bar["y"] < button["y"] and button["y"] + button["height"] < bar["y"] + bar["height"]


def build_on_the_home_page(app: FirmFinds) -> None:
    with_discord(app).open("/")
    home_bar(app).fill(DISCORD_LINK)
    app.button("Build prep sheet").click()
    website = app.page.locator(".home-hero").get_by_label("Employer's website")
    expect(website).to_be_visible()  # the fake site can't find Discord's website
    expect(app.page.locator(".home-hero").get_by_text("Employer's website")).to_be_visible()
    website.fill("discord.example")
    app.button("Build prep sheet").click()


def test_the_sheet_appears_right_below_the_landing_on_the_home_page(app: FirmFinds):
    """The landing stands apart from the sheet (2026-11-18): the sheet starts below
    the landing's band, not inside it."""
    build_on_the_home_page(app)

    expect(app.page.get_by_role("heading", name="Your prep sheet is ready")).to_be_visible()
    sheet = app.page.locator("#home-results .brief")
    expect(sheet).to_be_visible()
    expect(sheet.get_by_role("heading", name="The job")).to_be_visible()
    expect(app.page.locator(".home-landing .brief")).to_have_count(0)
    expect(app.page).to_have_url(re.compile(r"127\.0\.0\.1:\d+/$"))
    assert app.site.uses() == 1
    landing = app.page.locator(".home-landing").bounding_box()
    below = sheet.bounding_box()
    assert landing and below and below["y"] > landing["y"] + landing["height"]


def test_the_saved_sheets_start_below_the_landing_then_stay_under_the_top_bar(app: FirmFinds):
    """2026-11-18: the big headline sat level with the saved sheets beside it."""
    app.open("/")
    landing = app.page.locator(".home-landing").bounding_box()
    saved = app.prep_packs.bounding_box()
    assert landing and saved and saved["y"] >= landing["y"] + landing["height"]
    assert landing["width"] == app.page.viewport_size["width"]  # the band spans the screen

    app.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")

    def docked() -> bool:
        box = app.prep_packs.bounding_box()
        bar = app.page.locator(".top-bar").bounding_box()
        return bool(box and bar) and abs(box["y"] - (bar["height"] + 24)) <= 2

    eventually(docked)


@pytest.mark.parametrize("path", ["/new", "/prep", "/companies", "/jobs", "/ask", "/saved"])
def test_the_old_sites_addresses_open_the_home_page(app: FirmFinds, path: str):
    app.open(path)

    expect(app.page).to_have_url(re.compile(r"127\.0\.0\.1:\d+/$"))
    expect(home_bar(app)).to_be_visible()


def test_saved_sheets_and_the_sheets_sections_sit_beside_the_home_page(app: FirmFinds):
    build_on_the_home_page(app)
    app.expect_pack()

    expect(app.prep_packs).to_be_visible()
    expect(app.prep_packs).to_contain_text("Account Executive, Mobile Gaming")
    outline = app.page.get_by_role("navigation", name="In this prep sheet")
    expect(outline.get_by_role("button", name="Company snapshot")).to_be_visible()


def test_settings_leaves_the_home_page_behind_and_back_shows_it_again(app: FirmFinds):
    app.open("/")
    app.open_settings()  # without reloading, as the menu does

    expect(app.panel).to_be_hidden()
    expect(app.page.locator(".home-hero")).to_have_count(0)
    expect(app.uses_line).to_have_count(1)  # kept, hidden, for when uses change

    app.page.go_back()

    expect(app.page).to_have_url(re.compile(r"127\.0\.0\.1:\d+/$"))
    expect(home_bar(app)).to_be_visible()


def test_an_empty_bar_says_what_to_paste_and_spends_nothing(app: FirmFinds):
    app.open("/")
    app.button("Build prep sheet").click()

    expect(app.page.locator(".home-hero").get_by_role("alert")).to_have_text(
        "Paste the job's link or the whole posting."
    )
    assert app.site.uses() == 0


def test_the_bar_grows_for_a_posting_and_the_example_fills_it(app: FirmFinds):
    app.open("/")
    bar = home_bar(app)

    bar.fill("Acme\nProduct Design Intern\n" + "The work. " * 40)
    assert (bar.bounding_box() or {}).get("height", 0) > 200

    app.button("Try an example: Figma Intern").click()
    expect(bar).to_have_value(re.compile(r"^https://boards\.greenhouse\.io/figma/"))
    assert (bar.bounding_box() or {}).get("height", 0) < 100


def test_enter_in_the_bar_builds_and_in_a_posting_starts_a_line(app: FirmFinds):
    with_discord(app).open("/")
    bar = home_bar(app)

    bar.fill(DISCORD_LINK)
    bar.press("Enter")
    expect(app.page.locator("#prep-job")).to_contain_text("Role: Account Executive")
    expect(bar).to_have_value(DISCORD_LINK)

    bar.fill(posting_text())
    bar.press("End")
    bar.press("Enter")
    assert bar.input_value().endswith("\n") and app.site.uses("lookup") == 2  # read once


def test_a_phone_fits_the_home_page_without_sideways_scrolling(phone: FirmFinds):
    phone.open("/")

    expect(home_bar(phone)).to_be_visible()
    expect(phone.button("Build prep sheet")).to_be_visible()
    assert phone.page.evaluate(SIDEWAYS_SCROLL) <= 0


def test_a_long_link_stays_on_one_line_in_the_bar(app: FirmFinds):
    """2026-11-18: a long link wrapped onto a second line the bar cut in half."""
    app.open("/")
    bar = home_bar(app)
    one_line = (bar.bounding_box() or {}).get("height", 0)

    bar.fill("https://boards.greenhouse.io/figma/jobs/" + "1234567890" * 12)

    assert (bar.bounding_box() or {}).get("height", 0) == one_line
    assert bar.evaluate("box => box.scrollHeight <= box.clientHeight + 1")
    assert app.page.evaluate(SIDEWAYS_SCROLL) <= 0


def band_pixels(app: FirmFinds) -> str:
    return app.page.locator(".home-landing canvas.band-dots").evaluate("c => c.toDataURL()")


def hover_the_band(app: FirmFinds) -> None:
    """The cursor into the band beside the raised box, where the dots show."""
    box = app.page.locator(".home-landing").bounding_box()
    assert box
    for step in range(6):
        app.page.mouse.move(box["x"] + 60 + step * 8, box["y"] + 120 + step * 6)
    app.page.wait_for_timeout(600)


def test_the_dots_swell_under_the_cursor_like_a_lens(app: FirmFinds):
    """2026-11-18: "turn it slightly 3D, so the area near your cursor does something"."""
    app.open("/")
    canvas = app.page.locator(".home-landing canvas.band-dots")
    expect(canvas).to_have_attribute("aria-hidden", "true")
    app.page.mouse.move(1, 1)
    app.page.wait_for_timeout(300)
    still = band_pixels(app)

    hover_the_band(app)

    assert band_pixels(app) != still


def test_the_dots_stay_still_for_someone_who_asks_for_less_motion(app: FirmFinds):
    app.page.emulate_media(reduced_motion="reduce")
    app.open("/")
    app.page.mouse.move(1, 1)
    app.page.wait_for_timeout(300)
    still = band_pixels(app)

    hover_the_band(app)

    assert band_pixels(app) == still


# Counts how often the dots are drawn: each drawing starts by clearing the band's canvas.
COUNT_DRAWINGS = """
window.bandDrawings = 0;
const clear = CanvasRenderingContext2D.prototype.clearRect;
CanvasRenderingContext2D.prototype.clearRect = function (...args) {
  window.bandDrawings += 1;
  return clear.apply(this, args);
};
"""


def test_the_dotted_band_is_not_redrawn_as_the_page_scrolls_but_is_for_a_new_theme(
    app: FirmFinds,
):
    # Audit, 2026-11-20: any change to the page's root element redrew every dot, and
    # scrolling changes a style value there with each step.
    app.page.add_init_script(COUNT_DRAWINGS)
    app.open("/")
    app.page.evaluate("document.fonts.ready.then(() => true)")
    app.page.wait_for_function("window.bandDrawings > 0")
    app.page.wait_for_timeout(300)  # nothing left to settle: fonts, the box moving in
    before = app.page.evaluate("window.bandDrawings")

    for y in range(50, 650, 50):
        app.page.evaluate(f"window.scrollTo(0, {y})")
        app.page.wait_for_timeout(25)
    app.page.wait_for_timeout(200)
    assert app.page.evaluate("window.bandDrawings") == before

    app.page.evaluate("document.documentElement.setAttribute('data-theme', 'dark')")
    app.page.wait_for_function(f"window.bandDrawings > {before}")
