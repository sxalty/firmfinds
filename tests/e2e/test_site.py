"""The rest of the site: the menu, settings, other pages, phones, and the admin dashboard."""

import re
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from playwright.sync_api import expect

from tests.e2e.fake_supabase import FakeSupabase
from tests.e2e.firmfinds_page import ME, FirmFinds, eventually

PHONE = {"width": 390, "height": 844}
SIDEWAYS_SCROLL = "document.documentElement.scrollWidth - document.documentElement.clientWidth"


ABOUT_HEADING = "What's in a prep sheet"


def home_bar(app: FirmFinds):
    return app.page.locator(".home-hero").get_by_label("The job")


def expect_home(app: FirmFinds) -> None:
    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))
    expect(home_bar(app)).to_be_visible()


@pytest.mark.parametrize("path", ["/about", "/legal"])
def test_text_pages_open_with_a_band_and_their_contents_start_below_it(app: FirmFinds, path):
    """Every page opens with the home page's dotted band (2026-11-18), the title in it."""
    app.open(path)
    band = app.page.locator("#page-content > .page-band")
    expect(band.get_by_role("heading", level=1)).to_be_visible()

    contents = app.page.get_by_role("navigation", name="On this page")
    expect(contents).to_be_visible()
    band_box, contents_box = band.bounding_box(), contents.bounding_box()
    assert band_box and contents_box
    assert contents_box["y"] >= band_box["y"] + band_box["height"]


def test_about_explains_what_is_in_a_prep_sheet(app: FirmFinds):
    app.open()

    app.open_menu().get_by_role("link", name="About").click()

    expect(app.page).to_have_url(re.compile("/about$"))
    expect(app.page.get_by_role("heading", name=ABOUT_HEADING)).to_be_visible()


def test_each_page_has_its_own_address_and_title(app: FirmFinds):
    for path, title in (
        ("/", "FirmFinds: A Cited Prep Sheet for Any Job in Two Minutes"),
        ("/about", "About FirmFinds: How a Cited Prep Sheet Is Made"),
        ("/legal", "Privacy and Terms | FirmFinds"),
    ):
        app.open(path)
        expect(app.page).to_have_title(title)


@pytest.mark.parametrize(
    ("path", "heading"),
    [("/about", "About FirmFinds"), ("/legal", "Privacy and Terms")],
)
def test_text_pages_keep_the_top_bar_and_leave_the_tabs_out(app: FirmFinds, path, heading):
    app.open(path)

    expect(app.page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
    expect(app.panel).to_be_hidden()
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(app.button("Find on this page")).to_be_visible()
    expect(app.open_menu().get_by_role("link", name="Settings")).to_be_visible()


@pytest.mark.parametrize(
    ("path", "section", "heading"),
    [
        ("/about", "What's stored", "What's stored"),
        ("/legal", "Terms", "Terms"),
        ("/legal", "Acceptable use", "Acceptable use"),  # a smaller heading under Terms
    ],
)
def test_a_text_page_lists_its_sections_on_the_left(
    app: FirmFinds, path: str, section: str, heading: str
):
    # 2026-11-15: three columns like the main page, with a table of contents.
    app.open(path)
    contents = app.page.get_by_role("navigation", name="On this page")

    contents.get_by_role("button", name=section, exact=True).click()

    expect(app.page.get_by_role("heading", name=heading, exact=True)).to_be_focused()
    expect(contents.get_by_role("button", name=section, exact=True)).to_have_attribute(
        "aria-current", "true"
    )
    text = app.page.locator("#page-content").bounding_box()
    assert text and contents.bounding_box()["x"] + contents.bounding_box()["width"] <= text["x"]


@pytest.mark.parametrize("path", ["/about", "/legal"])
def test_a_text_page_fills_the_same_middle_column_as_the_main_page(app: FirmFinds, path: str):
    app.open()
    card = app.page.locator("#main").bounding_box()
    app.open(path)

    column = app.page.locator("#main").bounding_box()
    paragraph = app.page.locator("#page-content > p:not(.hint)").first.bounding_box()

    assert (column["x"], column["width"]) == (card["x"], card["width"])
    # The text runs to the column's right edge, where the page's boxes end.
    assert abs(paragraph["x"] + paragraph["width"] - (column["x"] + column["width"] - 16)) < 1


def test_a_phone_finds_a_text_pages_sections_in_the_menu(phone: FirmFinds):
    phone.open("/legal")
    expect(phone.page.get_by_role("navigation", name="On this page")).to_be_hidden()

    menu = phone.open_menu()
    menu.get_by_role("button", name="On this page").click()
    menu.get_by_role("button", name="Terms", exact=True).click()

    expect(phone.page.get_by_role("heading", name="Terms", exact=True)).to_be_focused()


def test_signing_in_works_from_a_text_page(app: FirmFinds):
    app.open("/about")

    app.sign_in()

    expect(app.page.get_by_role("heading", name="About FirmFinds")).to_be_visible()


def test_the_menu_offers_saved_sheets_only_on_the_home_page(phone: FirmFinds):
    """Saved sheets open on the home page, so other pages' menus leave them out."""
    phone.open("/about")
    expect(phone.open_menu().get_by_role("button", name="Your prep sheets")).to_be_hidden()

    phone.open("/settings")
    menu = phone.open_menu()
    expect(menu.get_by_role("button", name="Your prep sheets")).to_be_hidden()
    expect(menu.get_by_role("button", name="On this page")).to_be_hidden()  # it has none


def test_the_site_name_leaves_a_text_page(app: FirmFinds):
    app.open("/legal")

    app.page.get_by_role("link", name="FirmFinds", exact=True).click()

    expect_home(app)
    expect(app.page.get_by_role("heading", name="Privacy and Terms")).to_have_count(0)


def test_the_menu_has_home_first_and_it_leads_home_from_any_page(app: FirmFinds):
    """Home in the menu (2026-11-18), above everything else in it."""
    app.open("/about")
    menu = app.open_menu()
    expect(menu.get_by_role("link").first).to_have_text("Home")

    menu.get_by_role("link", name="Home").click()
    expect_home(app)
    expect(app.page.get_by_role("dialog", name="Menu")).to_be_hidden()

    app.open_settings()
    app.open_menu().get_by_role("link", name="Home").click()
    expect_home(app)
    expect(app.page.get_by_role("region", name="Settings")).to_be_hidden()


def test_home_in_the_menu_goes_to_the_top_of_the_home_page(app: FirmFinds):
    app.open()
    app.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    eventually(lambda: app.page.evaluate("window.scrollY") > 0)

    app.open_menu().get_by_role("link", name="Home").click()

    eventually(lambda: app.page.evaluate("window.scrollY") == 0)
    expect_home(app)


def test_the_site_name_leaves_settings(app: FirmFinds):
    app.open()
    app.open_settings()

    app.page.get_by_role("link", name="FirmFinds", exact=True).click()

    expect_home(app)
    expect(app.page.get_by_role("region", name="Settings")).to_be_hidden()


def test_settings_in_front_of_a_text_page_offers_none_of_its_sections(app: FirmFinds):
    """The page behind Settings is only hidden (debug round, 2026-11-21), so its "On this
    page" list mustn't be offered in the Menu meanwhile; Back shows the page and its list.
    On a phone, where the list is in the Menu rather than beside the page."""
    app.page.set_viewport_size(PHONE)
    app.open("/about")
    expect(app.open_menu().locator("#jump-toggle")).to_be_visible()
    app.page.keyboard.press("Escape")

    app.open_settings()
    expect(app.open_menu().locator("#jump-toggle")).to_be_hidden()
    app.page.keyboard.press("Escape")
    app.page.go_back()

    expect(app.page.locator("#page-content")).to_be_visible()
    expect(app.open_menu().locator("#jump-toggle")).to_be_visible()


def test_a_chosen_theme_applies_at_once_and_after_a_reload(app: FirmFinds):
    app.open()
    root = app.page.locator("html")

    settings = app.open_settings()
    settings.get_by_role("radio", name="Dark").check()
    expect(root).to_have_attribute("data-theme", "dark")
    # Phone browsers' address bar follows the chosen theme, whatever the device's own.
    bar_colors = app.page.locator('meta[name="theme-color"]')
    for index in range(2):
        expect(bar_colors.nth(index)).to_have_attribute("content", "#161c2a")

    app.open()
    expect(root).to_have_attribute("data-theme", "dark")


def test_settings_offer_theme_and_text_size_only_with_steps_easy_to_see(app: FirmFinds):
    """Font and spacing were removed and the text steps made bigger (2026-11-18): 17,
    19 and 21 px were too close to notice. A font kept by an older visit does nothing."""
    app.open()
    old = {"font": "lato", "spacing": "compact"}
    app.page.evaluate("old => localStorage.setItem('firmfinds-settings', JSON.stringify(old))", old)
    settings = app.open_settings()
    expect(settings.locator("legend")).to_have_text(["Theme", "Text size", "Copy text as"])
    expect(settings.get_by_role("radio", name=re.compile("Noto|Lato|Compact"))).to_have_count(0)
    body_size = "getComputedStyle(document.body).fontSize"
    assert app.page.evaluate(body_size) == "17px"

    settings.get_by_role("radio", name="Larger").check()
    assert app.page.evaluate(body_size) == "20px"
    settings.get_by_role("radio", name="Largest").check()
    assert app.page.evaluate(body_size) == "24px"

    app.page.reload()
    assert app.page.evaluate(body_size) == "24px"
    root = app.page.locator("html")
    expect(root).not_to_have_attribute("data-font", re.compile("."))
    expect(root).not_to_have_attribute("data-spacing", re.compile("."))
    assert "lato" not in app.page.evaluate("localStorage.getItem('firmfinds-settings')")


def test_settings_is_a_page_with_its_own_address_not_a_pop_up(app: FirmFinds):
    app.open()

    settings = app.open_settings()
    expect(app.page.locator("dialog[open]")).to_have_count(0)
    expect(app.page).to_have_title("Settings · FirmFinds")

    app.page.reload()
    expect(settings.get_by_role("radio", name="Dark")).to_be_visible()

    app.page.go_back()
    expect(home_bar(app)).to_be_visible()


def test_the_home_page_has_one_side_bar_its_saved_sheets(app: FirmFinds):
    app.open()

    expect(app.prep_packs).to_be_visible()
    expect(app.page.get_by_role("complementary").locator("visible=true")).to_have_count(1)


@pytest.mark.parametrize(
    "path",
    ["/settings", "/about", "/legal"],
)
def test_every_other_page_has_no_side_panels(app: FirmFinds, path: str):
    app.open(path)

    expect(app.page.get_by_role("complementary").locator("visible=true")).to_have_count(0)


def test_side_panels_follow_the_page_without_a_reload(app: FirmFinds):
    app.open()
    expect(app.prep_packs).to_be_visible()

    app.open_settings()
    expect(app.prep_packs).to_be_hidden()

    app.page.go_back()
    expect(app.prep_packs).to_be_visible()


def test_sign_in_is_a_pop_up_with_its_own_address(app: FirmFinds):
    app.open("/about")
    panel = app.page.get_by_role("heading", name=ABOUT_HEADING)

    dialog = app.open_sign_in()
    expect(app.page).to_have_url(re.compile("/sign-in$"))
    expect(panel).to_be_visible()  # the page behind stays as it was

    dialog.get_by_role("button", name="Create an account").click()
    expect(app.page).to_have_url(re.compile("/create-account$"))

    app.page.go_back()
    expect(app.page).to_have_url(re.compile("/about$"))
    expect(app.page.locator("dialog[open]")).to_have_count(0)


def test_closing_sign_in_or_signing_in_returns_to_the_same_page(app: FirmFinds):
    app.open("/about")
    app.open_sign_in().get_by_role("button", name="Close").click()
    expect(app.page).to_have_url(re.compile("/about$"))
    expect(app.page.get_by_role("heading", name=ABOUT_HEADING)).to_be_visible()

    app.sign_in()
    expect(app.page).to_have_url(re.compile("/about$"))


@pytest.mark.parametrize(
    ("path", "title"), [("/sign-in", "Sign in"), ("/create-account", "Create an account")]
)
def test_a_link_to_sign_in_opens_the_pop_up_over_the_main_page(
    app: FirmFinds, path: str, title: str
):
    app.open(path)

    dialog = app.page.get_by_role("dialog", name=title)
    expect(dialog).to_be_visible()
    expect(app.page).to_have_url(re.compile(f"{path}$"))

    dialog.get_by_role("button", name="Close").click()
    expect_home(app)


def test_a_signed_in_reader_who_opens_sign_in_goes_to_the_main_page(app: FirmFinds):
    app.open()
    app.sign_in()

    app.open("/sign-in")

    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))


def test_settings_follow_the_account(app: FirmFinds, second_device):
    app.open()
    app.sign_in()
    settings = app.open_settings()
    settings.get_by_role("radio", name="Dark").check()
    expect(app.page.locator("html")).to_have_attribute("data-theme", "dark")

    eventually(lambda: app.site.preferences.get(FakeSupabase.user_id(ME))["theme"] == "dark")

    other_device = second_device().open()
    other_device.sign_in()

    expect(other_device.page.locator("html")).to_have_attribute("data-theme", "dark")


def test_find_on_this_page_counts_matches(app: FirmFinds):
    app.open()
    app.build_sheet()

    app.button("Find on this page").click()
    app.page.get_by_role("searchbox", name="Find on this page").fill("Jane Doe")

    expect(app.page.locator("#find-count")).to_have_text(re.compile(r"1 of \d+"))


def test_privacy_and_terms_opens_from_the_footer(app: FirmFinds):
    app.open()

    app.page.get_by_role("contentinfo").get_by_role("link", name="Privacy and Terms").click()

    expect(app.page).to_have_url(re.compile("/legal$"))
    expect(app.page.get_by_role("heading", name="Privacy and Terms")).to_be_visible()


def test_a_page_that_does_not_exist_leads_back_home(app: FirmFinds):
    response = app.page.goto(f"{app.site.url}/no-such-page")

    assert response.status == 404
    expect(app.page.get_by_role("heading", name="We can't find that page")).to_be_visible()
    app.page.get_by_role("link", name="Paste a job on FirmFinds").click()
    expect_home(app)


# ----- Phones -----


@pytest.fixture
def phone(app: FirmFinds) -> FirmFinds:
    app.page.set_viewport_size(PHONE)
    return app


def test_a_phone_can_build_a_sheet_and_nothing_scrolls_sideways(phone: FirmFinds):
    phone.open()
    expect(home_bar(phone)).to_be_visible()

    phone.build_sheet()

    assert phone.page.evaluate(SIDEWAYS_SCROLL) <= 0


def test_a_phone_fits_the_logo_and_sign_in_on_one_row(phone: FirmFinds):
    phone.open()

    logo = phone.page.get_by_role("img", name="FirmFinds").bounding_box()
    sign_in = phone.page.get_by_role("button", name="Sign in", exact=True).bounding_box()

    assert logo and logo["width"] > 0
    assert sign_in and sign_in["x"] + sign_in["width"] <= phone.page.viewport_size["width"]


def test_a_phone_finds_saved_sheets_and_sections_in_the_menu(phone: FirmFinds):
    phone.open()
    phone.build_sheet()
    expect(phone.page.get_by_role("navigation", name="In this prep sheet")).to_be_hidden()

    menu = phone.open_menu()
    menu.get_by_role("button", name="In this prep sheet").click()
    menu.get_by_role("button", name="People to know").click()
    expect(phone.pack.get_by_role("heading", name="People to know")).to_be_focused()

    menu = phone.open_menu()
    menu.get_by_role("button", name="Your prep sheets").click()
    menu.get_by_role("button", name="Data Analyst Intern", exact=False).first.click()
    expect(phone.page.get_by_text("Saved prep sheet from")).to_be_visible()


# ----- The admin dashboard -----


def test_the_dashboard_still_loads_after_the_sign_in_is_renewed(app: FirmFinds):
    """Regression (2026-12-02): the dashboard kept the sign-in it was opened with, so once
    Supabase renewed it (hourly) and the old one expired, a new period was refused."""
    app.site.admins.add(FakeSupabase.user_id(ME))
    app.open()
    app.sign_in()
    app.open_menu().get_by_role("button", name="Dashboard").click()
    dashboard = app.page.get_by_role("region", name="Dashboard")
    expect(dashboard.get_by_role("heading", name="At a glance")).to_be_visible()

    old = app.page.evaluate("accessToken")
    app.site.auth.private_key = ec.generate_private_key(ec.SECP256R1())  # the old one fails
    app.page.evaluate("auth.auth.refreshSession().then(() => true)")
    app.page.wait_for_function("(old) => accessToken !== old", arg=old)
    dashboard.get_by_role("radio", name="30 days").check()

    signal = dashboard.locator(".signal").filter(has_text="Prep sheets built")
    expect(signal.locator(".signal-note").last).to_have_text("the 30 days before")


def test_an_admin_sees_a_greenhouse_sheet_counted_and_can_take_the_numbers_out(app: FirmFinds):
    """The finish line the owner agreed (2026-11-18): the four signals, a period switch, where
    postings come from, how the website was found, details on demand, and the CSV."""
    from tests.e2e.test_prep import DISCORD_LINK, with_discord

    app.site.admins.add(FakeSupabase.user_id(ME))
    with_discord(app).open()
    app.sign_in()
    app.prep(DISCORD_LINK, website="discord.example")
    app.expect_pack()

    app.open_menu().get_by_role("button", name="Dashboard").click()
    dashboard = app.page.get_by_role("region", name="Dashboard")
    expect(dashboard.get_by_role("heading", name="At a glance")).to_be_visible()
    built = dashboard.locator(".signal").filter(has_text="Prep sheets built")
    expect(built.locator(".signal-value")).to_have_text("1")
    expect(built).to_contain_text("the 7 days before")
    sources = dashboard.locator(".dashboard-section").filter(has_text="Where postings come from")
    expect(sources.locator(".bar-list li").first).to_contain_text("Greenhouse")
    expect(sources.locator(".bar-list li").first).to_contain_text("1")
    found = dashboard.locator(".dashboard-section").filter(has_text="website was found")
    expect(found.locator("li").filter(has_text="Typed in by the person")).to_contain_text("1")

    dashboard.get_by_role("radio", name="30 days").check()
    expect(built.locator(".signal-note").last).to_have_text("the 30 days before")

    dashboard.get_by_role("button", name="Details").first.click()
    details = dashboard.locator(".sheet-details:not([hidden])")
    expect(details).to_contain_text("Greenhouse")
    expect(details).not_to_contain_text("Tokens")  # kept in the CSV only (2026-11-19)

    with app.page.expect_download() as download:
        dashboard.get_by_role("button", name="Download CSV").click()
    assert download.value.suggested_filename.endswith("_30_days.csv")
    text = Path(download.value.path()).read_text(encoding="utf-8")
    assert '"Posting read from"' in text and "Discord" in text and "Greenhouse" in text
    assert '"Tokens"' in text

    app.page.evaluate("navigator.clipboard.writeText = async (text) => { window.copied = text; }")
    dashboard.get_by_role("button", name="Copy summary").click()
    assert "1 prep sheet" in app.page.evaluate("window.copied")


def open_dashboard(app: FirmFinds, credits_left: int):
    app.site.admins.add(FakeSupabase.user_id(ME))
    # Signing in waits for the uses line, which a pause for everyone replaces, so the credits
    # drop only once signed in.
    app.site.credits_left = lambda: max(credits_left, 900)
    app.open()
    app.sign_in()
    app.site.credits_left = lambda: credits_left
    app.open_menu().get_by_role("button", name="Dashboard").click()
    dashboard = app.page.get_by_role("region", name="Dashboard")
    expect(dashboard.get_by_role("heading", name="Limits right now")).to_be_visible()
    return dashboard


def test_the_dashboard_is_a_page_under_the_top_bar_and_menu(app: FirmFinds):
    """2026-11-18: as a full-screen pop-up it hid the menu, didn't match the rest of
    the site, and its dots had no lens. Close, Back and Home leave it."""
    dashboard = open_dashboard(app, credits_left=900)

    expect(app.page.locator("#menu-button")).to_be_visible()
    expect(app.page.locator("dialog[open]")).to_have_count(0)
    canvas = dashboard.locator(".page-band canvas.band-dots")
    expect(canvas).to_have_count(1)
    app.page.mouse.move(1, 1)
    app.page.wait_for_timeout(300)
    still = canvas.evaluate("c => c.toDataURL()")
    box = dashboard.locator(".page-band").bounding_box()
    assert box
    for step in range(6):  # the cursor across the band, left of the title
        app.page.mouse.move(box["x"] + 20 + step * 6, box["y"] + 40 + step * 4)
    app.page.wait_for_timeout(600)
    assert canvas.evaluate("c => c.toDataURL()") != still  # the lens moved the dots
    expect(app.page).to_have_title("Dashboard · FirmFinds")
    expect(app.page.locator(".home-hero")).to_be_hidden()

    dashboard.get_by_role("button", name="Close").click()
    expect(dashboard).to_have_count(0)
    expect(app.page.locator(".home-hero")).to_be_visible()

    app.open_menu().get_by_role("button", name="Dashboard").click()
    expect(dashboard.get_by_role("heading", name="At a glance")).to_be_visible()
    app.page.go_back()
    expect(dashboard).to_have_count(0)
    expect(app.page.locator(".home-hero")).to_be_visible()

    app.open_menu().get_by_role("button", name="Dashboard").click()
    expect(dashboard.get_by_role("heading", name="At a glance")).to_be_visible()
    app.open_menu().get_by_role("link", name="Home").click()
    expect(dashboard).to_have_count(0)
    expect(app.page.locator(".home-hero")).to_be_visible()


def test_an_empty_dashboard_says_why_it_is_empty(app: FirmFinds):
    """The owner saw 0 sheets after building one before the dashboard began counting."""
    dashboard = open_dashboard(app, credits_left=900)

    expect(dashboard.locator(".dashboard-empty")).to_contain_text("No prep sheets counted yet")


def test_the_dashboard_crosses_a_limit_that_is_stopping_people(app: FirmFinds):
    # Fewer credits than one prep sheet can spend: research is paused for everyone.
    dashboard = open_dashboard(app, credits_left=14)

    everyone = dashboard.get_by_role("listitem").filter(has_text="Research for everyone")
    expect(everyone).to_contain_text("✕")
    expect(everyone).to_contain_text("Stopping people: Research for everyone Paused")


def test_the_dashboard_ticks_every_limit_while_none_stops_anyone(app: FirmFinds):
    dashboard = open_dashboard(app, credits_left=900)

    limits = dashboard.locator(".limit-checks li")
    expect(limits).to_have_count(4)
    expect(dashboard.locator(".limit-checks li.ok")).to_have_count(4)
    expect(dashboard).not_to_contain_text("✕")


def test_the_dashboard_is_not_offered_to_other_accounts(app: FirmFinds):
    app.open()
    app.sign_in()

    menu = app.open_menu()

    expect(menu.get_by_role("link", name="Settings")).to_be_visible()
    expect(menu.get_by_role("button", name="Dashboard")).to_have_count(0)
