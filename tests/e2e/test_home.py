"""The home page: the same top bar, menu, colors and fonts as the rest of the site, with the
headline and one big bar in a raised box on a dotted band, and the prep sheet right below the
band. The bar is Prep for a job's own box, moved into the page while it shows."""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.firmfinds_page import FirmFinds, eventually
from tests.e2e.test_prep import DISCORD_LINK, ROLE, WriterWaits, with_discord
from tests.fakes import posting_text

SIDEWAYS_SCROLL = "document.documentElement.scrollWidth - document.documentElement.clientWidth"
HEADLINE = "Paste a job. Get a cited prep sheet in two minutes."
# How far below the landing's bottom edge the sheet starts, in pixels.
SHEET_BELOW_LANDING = """() =>
  document.querySelector("#home-results .brief").getBoundingClientRect().top -
  document.querySelector(".home-landing").getBoundingClientRect().bottom"""


def test_the_home_page_keeps_the_top_bar_and_menu_and_leads_with_the_big_bar(app: FirmFinds):
    app.open("/")

    expect(app.page.get_by_role("heading", name=HEADLINE)).to_be_visible()
    expect(app.home_bar).to_be_visible()
    # Few words: no line under the headline, promises, hints or uses line.
    hero = app.page.locator(".home-hero")
    for gone in ("A link from a company's", "Every fact links to its source", "Takes about"):
        expect(hero.get_by_text(gone)).to_have_count(0)
    expect(app.uses_line).to_be_hidden()  # 3 of 3 left: nothing worth saying yet
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(app.open_menu().get_by_role("link", name="Settings")).to_be_visible()
    app.page.keyboard.press("Escape")
    expect(app.page.get_by_role("complementary").locator("visible=true")).to_have_count(1)
    expect(app.prep_packs).to_contain_text("Prep sheets you build appear here.")


def test_the_button_sits_inside_the_bar_at_a_normal_size(app: FirmFinds):
    """A big bar with its button inside, not a tall slab."""
    app.open("/")
    bar = app.page.locator(".home-hero .prep-bar").bounding_box()
    button = app.button("Build prep sheet").bounding_box()

    assert bar and button and bar["height"] >= 72
    assert button["height"] <= 50 and button["width"] <= 200  # slim
    assert bar["x"] < button["x"] and button["x"] + button["width"] < bar["x"] + bar["width"]
    assert bar["y"] < button["y"] and button["y"] + button["height"] < bar["y"] + bar["height"]


def build_on_the_home_page(app: FirmFinds) -> None:
    with_discord(app).open("/")
    app.home_bar.fill(DISCORD_LINK)
    app.button("Build prep sheet").click()
    website = app.page.locator(".home-hero").get_by_label("Employer's website")
    expect(website).to_be_visible()  # the fake site can't find Discord's website
    expect(app.page.locator(".home-hero").get_by_text("Employer's website")).to_be_visible()
    website.fill("discord.example")
    app.button("Build prep sheet").click()


def test_the_sheet_appears_right_below_the_landing_on_the_home_page(app: FirmFinds):
    """The landing stands apart from the sheet: the sheet starts below
    the landing's band, not inside it."""
    build_on_the_home_page(app)

    expect(app.page.get_by_role("heading", name="Your prep sheet is ready")).to_be_visible()
    sheet = app.page.locator("#home-results .brief")
    expect(sheet).to_be_visible()
    expect(sheet.get_by_role("heading", name="The job")).to_be_visible()
    expect(app.page.locator(".home-landing .brief")).to_have_count(0)
    expect(app.page).to_have_url(re.compile(r"127\.0\.0\.1:\d+/$"))
    assert app.site.uses() == 1
    # Both read at the same moment: the page is still scrolling smoothly to the sheet, and
    # two separate reads caught two points of that scroll, so the sheet seemed to start
    # inside the landing (failed in 2 of 2 full runs; it was 234 px below).
    gap = app.page.evaluate(SHEET_BELOW_LANDING)
    assert gap > 0


@pytest.mark.parametrize("way_back", ["the site name", "Back"])
def test_a_sheet_still_being_built_carries_on_through_a_visit_to_settings(
    app: FirmFinds, way_back: str
):
    """Regression: coming back from Settings loaded the home page
    again, so a sheet still being built never showed up, though its use was spent."""
    writer = app.site.llm = WriterWaits()
    build_on_the_home_page(app)
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()
    app.page.evaluate("window.stillThisPage = true")  # gone if the page loads again

    app.open_settings()
    expect(app.page.get_by_role("heading", name=HEADLINE)).to_be_hidden()
    expect(app.panel).to_be_hidden()
    expect(app.uses_line).to_have_count(1)  # kept, hidden, for when uses change
    if way_back == "Back":
        app.page.go_back()
    else:
        app.page.get_by_role("link", name="FirmFinds", exact=True).click()
    expect(app.page.get_by_role("heading", name=HEADLINE)).to_be_visible()
    expect(app.page.get_by_role("region", name="Settings")).to_be_hidden()
    writer.go.set()

    expect(app.page.get_by_role("heading", name="Your prep sheet is ready")).to_be_visible()
    expect(app.page.locator("#home-results .brief")).to_be_visible()
    assert app.page.evaluate("window.stillThisPage") is True
    assert app.site.uses() == 1


def test_settings_stands_in_front_of_the_home_page_and_leaves_it_as_it_was(app: FirmFinds):
    """The home page stays in the page, hidden, while Settings shows: nothing of it is
    offered there, and coming back shows it as it was, with its own tab title."""
    build_on_the_home_page(app)
    expect(app.page.get_by_role("heading", name="Your prep sheet is ready")).to_be_visible()
    sheet_title = f"{ROLE} at Discord · FirmFinds"
    expect(app.page).to_have_title(sheet_title)

    app.open_settings()
    expect(app.page).to_have_title("Settings · FirmFinds")
    expect(app.page.locator("#brief-outline")).to_be_hidden()
    expect(app.page.locator("#home-results .brief")).to_be_hidden()

    app.page.get_by_role("link", name="FirmFinds", exact=True).click()
    expect(app.page).to_have_title(sheet_title)
    expect(app.page.locator("#home-results .brief")).to_be_visible()
    expect(app.page.locator("#brief-outline")).to_be_visible()


def test_coming_back_from_settings_gives_the_home_page_its_own_title_again(app: FirmFinds):
    app.open("/")
    home_title = app.page.title()
    app.open_settings()
    app.page.go_back()
    expect(app.page.get_by_role("heading", name=HEADLINE)).to_be_visible()
    expect(app.page).to_have_title(home_title)


def test_the_saved_sheets_start_below_the_landing_then_stay_under_the_top_bar(app: FirmFinds):
    """Regression: the big headline sat level with the saved sheets beside it."""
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


def test_saved_sheets_and_the_sheets_sections_sit_beside_the_home_page(app: FirmFinds):
    build_on_the_home_page(app)
    app.expect_pack()

    expect(app.prep_packs).to_be_visible()
    expect(app.prep_packs).to_contain_text("Account Executive, Mobile Gaming")
    outline = app.page.get_by_role("navigation", name="In this prep sheet")
    expect(outline.get_by_role("button", name="Company snapshot")).to_be_visible()


def test_the_bar_grows_for_a_posting_and_the_example_fills_it(app: FirmFinds):
    app.open("/")
    bar = app.home_bar

    bar.fill("Acme\nProduct Design Intern\n" + "The work. " * 40)
    assert (bar.bounding_box() or {}).get("height", 0) > 200

    app.button("Try an example: Figma Intern").click()
    expect(bar).to_have_value(re.compile(r"^https://boards\.greenhouse\.io/figma/jobs/\d+$"))
    assert (bar.bounding_box() or {}).get("height", 0) < 100


def test_typing_keeps_the_bar_until_the_text_outgrows_it(app: FirmFinds):
    """Regression: the bar grew into the big posting box at the first typed letter, since
    "h" isn't a link yet, and shrank back once the link was whole."""
    app.open("/")
    bar = app.home_bar
    one_line = (bar.bounding_box() or {}).get("height", 0)

    for typed in ("https://jobs.example/intern", "Acme design intern"):
        bar.fill("")
        bar.press_sequentially(typed)
        assert (bar.bounding_box() or {}).get("height", 0) == one_line, typed

    bar.press_sequentially(" in Chicago, paid hourly, with user research and prototyping" * 2)
    assert (bar.bounding_box() or {}).get("height", 0) > 200
    expect(bar).to_be_focused()  # still typing

    bar.fill("Acme design intern")
    assert (bar.bounding_box() or {}).get("height", 0) == one_line


def test_enter_in_the_bar_builds_and_in_a_posting_starts_a_line(app: FirmFinds):
    with_discord(app).open("/")
    bar = app.home_bar

    bar.fill(DISCORD_LINK)
    bar.press("Enter")
    expect(app.page.locator("#prep-job")).to_contain_text("Role: Account Executive")
    expect(bar).to_have_value(DISCORD_LINK)

    bar.fill(posting_text())
    bar.press("End")
    bar.press("Enter")
    assert bar.input_value().endswith("\n") and app.site.uses("lookup") == 2  # read once


def test_a_long_link_stays_on_one_line_in_the_bar(app: FirmFinds):
    """Regression: a long link wrapped onto a second line the bar cut in half."""
    app.open("/")
    bar = app.home_bar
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
    """The band is slightly 3D: the dots near the cursor swell, like a lens."""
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
    # Regression: any change to the page's root element redrew every dot, and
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


def test_clear_shows_only_when_there_is_something_to_clear(app: FirmFinds):
    """An empty bar has nothing to clear, so its Clear button stays out of sight."""
    app.open("/")
    clear = app.panel.get_by_role("button", name="Clear")
    expect(clear).to_be_hidden()

    app.home_bar.fill("https://jobs.example/intern")
    expect(clear).to_be_visible()

    clear.click()
    expect(app.home_bar).to_have_value("")
    expect(clear).to_be_hidden()
