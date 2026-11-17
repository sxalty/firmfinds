"""The new home page at /new (2026-11-17): the same top bar, menu, colors and fonts
as the rest of the site, with one big bar first, a small hint under it, and the prep sheet
right below it. The bar is Prep for a job's own box, borrowed while the page shows."""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.firmfinds_page import FirmFinds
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


def test_the_new_home_keeps_the_top_bar_and_menu_and_leads_with_the_big_bar(app: FirmFinds):
    app.open("/new")

    expect(app.page.get_by_role("heading", name=HEADLINE)).to_be_visible()
    expect(home_bar(app)).to_be_visible()
    expect(app.page.locator(".home-hero").get_by_text("A link from a company's")).to_be_visible()
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(app.open_menu().get_by_role("link", name="Settings")).to_be_visible()
    app.page.keyboard.press("Escape")
    expect(app.tab("Research a company")).to_be_hidden()
    expect(app.page.get_by_role("complementary").locator("visible=true")).to_have_count(1)
    expect(app.prep_packs).to_contain_text("Prep sheets you build appear here.")
    for tool in ("Research a company", "Find companies", "Find jobs", "Ask your briefs"):
        expect(app.page.get_by_role("link", name=tool, exact=True)).to_be_visible()


def test_the_button_sits_inside_the_bar_at_a_normal_size(app: FirmFinds):
    """The owner's picture (2026-11-17): a big bar with its button inside, not a tall slab."""
    app.open("/new")
    bar = app.page.locator(".home-hero .prep-bar").bounding_box()
    button = app.button("Build prep sheet").bounding_box()

    assert bar and button and bar["height"] >= 72
    assert button["height"] <= 56 and button["width"] <= 220
    assert bar["x"] < button["x"] and button["x"] + button["width"] < bar["x"] + bar["width"]
    assert bar["y"] < button["y"] and button["y"] + button["height"] < bar["y"] + bar["height"]


def test_the_old_main_page_is_unchanged(app: FirmFinds):
    app.open("/")

    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")
    expect(app.page.locator("#home-prep")).to_have_count(0)


def build_on_the_home_page(app: FirmFinds) -> None:
    with_discord(app).open("/new")
    home_bar(app).fill(DISCORD_LINK)
    app.button("Build prep sheet").click()
    website = app.page.locator(".home-hero").get_by_label("Employer's website")
    expect(website).to_be_visible()  # the fake site can't find Discord's: asked as on /prep
    expect(app.page.locator(".home-hero").get_by_text("Employer's website")).to_be_visible()
    website.fill("discord.example")
    app.button("Build prep sheet").click()


def test_the_sheet_appears_right_below_the_bar_on_the_home_page(app: FirmFinds):
    build_on_the_home_page(app)

    expect(app.page.get_by_role("heading", name="Your prep sheet is ready")).to_be_visible()
    sheet = app.page.locator(".home-hero .brief")
    expect(sheet).to_be_visible()
    expect(sheet.get_by_role("heading", name="The job")).to_be_visible()
    expect(app.page).to_have_url(re.compile("/new$"))
    assert app.site.uses() == 1
    bar = app.page.locator(".home-hero .prep-bar").bounding_box()
    below = sheet.bounding_box()
    assert bar and below and below["y"] > bar["y"] + bar["height"]


def test_the_old_site_is_back_to_four_tabs_without_prep(app: FirmFinds):
    """2026-11-17: "Old screen doesn't have prep for a job"."""
    app.open("/")

    expect(app.page.get_by_role("tab")).to_have_count(4)
    for name in ("Research a company", "Find companies", "Find jobs", "Ask your briefs"):
        expect(app.tab(name)).to_be_visible()
    expect(app.tab("Prep for a job")).to_have_count(0)
    expect(app.panel("Prep for a job")).to_be_hidden()


def test_the_old_prep_address_opens_the_new_home_page(app: FirmFinds):
    app.open("/prep")

    expect(app.page).to_have_url(re.compile("/new$"))
    expect(home_bar(app)).to_be_visible()


def test_saved_sheets_and_the_sheets_sections_sit_beside_the_home_page(app: FirmFinds):
    build_on_the_home_page(app)
    app.expect_pack()

    expect(app.prep_packs).to_be_visible()
    expect(app.prep_packs).to_contain_text("Account Executive, Mobile Gaming")
    outline = app.page.get_by_role("navigation", name="In this prep sheet")
    expect(outline.get_by_role("button", name="Company snapshot")).to_be_visible()


def test_leaving_the_home_page_without_a_reload_leaves_prep_behind(app: FirmFinds):
    app.open("/new")
    app.page.evaluate("goTo('/')")  # as a tab or menu does, without reloading

    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")
    expect(app.panel("Prep for a job")).to_be_hidden()
    expect(app.page.locator(".home-hero")).to_have_count(0)


def test_back_to_the_home_page_shows_it_again(app: FirmFinds):
    app.open("/new")
    app.page.evaluate("goTo('/companies')")
    expect(app.tab("Find companies")).to_have_attribute("aria-selected", "true")

    app.page.go_back()

    expect(app.page).to_have_url(re.compile("/new$"))
    expect(home_bar(app)).to_be_visible()
    expect(app.tab("Research a company")).to_be_hidden()


def test_an_empty_bar_says_what_to_paste_and_spends_nothing(app: FirmFinds):
    app.open("/new")
    app.button("Build prep sheet").click()

    expect(app.page.locator(".home-hero").get_by_role("alert")).to_have_text(
        "Paste the job's link or the whole posting."
    )
    assert app.site.uses() == 0


def test_the_bar_grows_for_a_posting_and_the_example_fills_it(app: FirmFinds):
    app.open("/new")
    bar = home_bar(app)

    bar.fill("Acme\nProduct Design Intern\n" + "The work. " * 40)
    assert (bar.bounding_box() or {}).get("height", 0) > 200

    app.button("Try an example: Figma intern").click()
    expect(bar).to_have_value(re.compile(r"^https://boards\.greenhouse\.io/figma/"))
    assert (bar.bounding_box() or {}).get("height", 0) < 100


def test_enter_in_the_bar_builds_and_in_a_posting_starts_a_line(app: FirmFinds):
    with_discord(app).open("/new")
    bar = home_bar(app)

    bar.fill(DISCORD_LINK)
    bar.press("Enter")
    expect(app.page.locator("#prep-job")).to_contain_text("Role: Account Executive")
    expect(bar).to_have_value(DISCORD_LINK)

    bar.fill(posting_text())
    bar.press("End")
    bar.press("Enter")
    assert bar.input_value().endswith("\n") and app.site.uses("lookup") == 2  # read once


def test_a_phone_fits_the_new_home_without_sideways_scrolling(phone: FirmFinds):
    phone.open("/new")

    expect(home_bar(phone)).to_be_visible()
    expect(phone.button("Build prep sheet")).to_be_visible()
    assert phone.page.evaluate(SIDEWAYS_SCROLL) <= 0
