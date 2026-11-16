"""The rest of the site: the menu, settings, other pages, phones, and the admin dashboard."""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.fake_supabase import FakeSupabase
from tests.e2e.firmfinds_page import ME, FirmFinds, eventually

PHONE = {"width": 390, "height": 844}
SIDEWAYS_SCROLL = "document.documentElement.scrollWidth - document.documentElement.clientWidth"


def test_the_tabs_switch_and_the_arrow_keys_move_between_them(app: FirmFinds):
    app.open()

    app.open_tab("Find jobs")
    expect(app.panel("Find jobs")).to_be_visible()
    expect(app.panel("Research a company")).to_be_hidden()

    app.tab("Find jobs").press("ArrowRight")
    expect(app.tab("Ask your briefs")).to_be_focused()
    expect(app.tab("Ask your briefs")).to_have_attribute("aria-selected", "true")


def test_about_explains_how_a_brief_is_made(app: FirmFinds):
    app.open()

    app.open_menu().get_by_role("link", name="About").click()

    expect(app.page).to_have_url(re.compile("/about$"))
    expect(app.page.get_by_role("heading", name="How a brief is made")).to_be_visible()


def test_each_tool_opens_directly_from_its_own_address(app: FirmFinds):
    for path, tab, title in (
        ("/companies", "Find companies", "Find Companies by Industry and Location | FirmFinds"),
        ("/jobs", "Find jobs", "Find Remote Jobs and Research the Employer | FirmFinds"),
        ("/ask", "Ask your briefs", "Ask Your Company Briefs | FirmFinds"),
        ("/", "Research a company", "FirmFinds: Free Company Research with Cited Sources"),
    ):
        app.open(path)
        expect(app.tab(tab)).to_have_attribute("aria-selected", "true")
        expect(app.panel(tab)).to_be_visible()
        expect(app.page).to_have_title(title)


def test_clicking_a_tab_keeps_what_was_typed_on_the_page(app: FirmFinds):
    app.open()
    company = app.panel("Research a company").get_by_role("textbox").first
    company.fill("Datadog")

    app.open_tab("Find jobs")
    app.open_tab("Research a company")

    expect(company).to_have_value("Datadog")


def test_ctrl_click_opens_a_tool_in_a_new_browser_tab(app: FirmFinds):
    app.open()

    with app.page.context.expect_page() as opened:
        app.tab("Find jobs").click(modifiers=["Control"])

    expect(opened.value).to_have_url(re.compile("/jobs$"))
    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")


def test_tabs_change_the_address_and_back_returns_to_the_last_tab(app: FirmFinds):
    app.open()

    app.open_tab("Find companies")
    expect(app.page).to_have_url(re.compile("/companies$"))
    app.open_tab("Find jobs")
    expect(app.page).to_have_url(re.compile("/jobs$"))

    app.page.go_back()
    expect(app.page).to_have_url(re.compile("/companies$"))
    expect(app.tab("Find companies")).to_have_attribute("aria-selected", "true")
    app.page.go_back()
    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")


def test_the_site_name_goes_home_from_another_tool(app: FirmFinds):
    app.open("/jobs")

    app.page.get_by_role("link", name="FirmFinds", exact=True).click()

    expect(app.page).to_have_url(re.compile("/$"))
    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")


def test_a_saved_card_opens_the_right_tool_and_address(app: FirmFinds):
    app.open()
    app.find_jobs()
    app.button("Save job").click()
    app.open_saved_page()

    app.button("Research Northwind Analytics →").click()

    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))
    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")
    expect(app.page.get_by_label("Company name")).to_have_value("Northwind Analytics")


@pytest.mark.parametrize(
    ("path", "heading"),
    [("/about", "About FirmFinds"), ("/legal", "Privacy and Terms")],
)
def test_text_pages_keep_the_top_bar_and_leave_the_tabs_out(app: FirmFinds, path, heading):
    app.open(path)

    expect(app.page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
    expect(app.tab("Research a company")).to_be_hidden()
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


def test_a_past_brief_opens_from_a_text_page(phone: FirmFinds):
    phone.open()
    phone.research()
    phone.open("/about")

    menu = phone.open_menu()
    menu.get_by_role("button", name="Your past briefs").click()
    menu.get_by_role("button", name="Acme").first.click()

    expect(phone.page).to_have_url(re.compile(f"^{re.escape(phone.site.url)}/$"))
    expect(phone.brief).to_contain_text("Acme sells monitoring software.")
    expect(phone.page.get_by_role("heading", name="How a brief is made")).to_have_count(0)

    phone.page.go_back()
    expect(phone.page.get_by_role("heading", name="How a brief is made")).to_be_visible()


def test_the_site_name_leaves_a_text_page(app: FirmFinds):
    app.open("/legal")

    app.page.get_by_role("link", name="FirmFinds", exact=True).click()

    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))
    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")
    expect(app.page.get_by_role("heading", name="Privacy and Terms")).to_have_count(0)


def test_a_chosen_theme_applies_at_once_and_after_a_reload(app: FirmFinds):
    app.open()
    root = app.page.locator("html")

    settings = app.open_settings()
    settings.get_by_role("radio", name="Dark").check()
    expect(root).to_have_attribute("data-theme", "dark")

    app.open()
    expect(root).to_have_attribute("data-theme", "dark")


def test_settings_is_a_page_with_its_own_address_not_a_pop_up(app: FirmFinds):
    app.open()

    settings = app.open_settings()
    expect(app.page.locator("dialog[open]")).to_have_count(0)
    expect(app.page).to_have_title("Settings · FirmFinds")

    app.page.reload()
    expect(settings.get_by_role("radio", name="Dark")).to_be_visible()

    app.page.go_back()
    expect(app.tab("Research a company")).to_be_visible()


@pytest.mark.parametrize(
    ("path", "side_bars"),
    [
        ("/", ["Your past briefs"]),
        ("/companies", ["Saved companies", "Your past searches"]),
        ("/jobs", ["Saved jobs", "Your past searches"]),
    ],
)
def test_the_main_page_and_two_tools_each_have_their_own_side_bars(
    app: FirmFinds, path: str, side_bars: list[str]
):
    app.open(path)

    for name in side_bars:
        expect(app.page.get_by_role("complementary", name=name)).to_be_visible()
    expect(app.page.get_by_role("complementary").locator("visible=true")).to_have_count(
        len(side_bars)
    )


def test_saved_items_sit_left_and_past_searches_right(app: FirmFinds):
    app.open("/jobs")

    saved = app.page.get_by_role("complementary", name="Saved jobs").bounding_box()
    searches = app.page.get_by_role("complementary", name="Your past searches").bounding_box()

    assert saved and searches and saved["x"] < searches["x"]


@pytest.mark.parametrize(
    "path",
    ["/ask", "/saved", "/settings", "/about", "/legal"],
)
def test_every_other_page_has_no_side_panels(app: FirmFinds, path: str):
    app.open(path)

    expect(app.page.get_by_role("complementary").locator("visible=true")).to_have_count(0)


def test_side_panels_follow_the_page_without_a_reload(app: FirmFinds):
    app.open()
    expect(app.past_briefs).to_be_visible()

    app.open_settings()
    expect(app.past_briefs).to_be_hidden()

    app.page.go_back()
    expect(app.past_briefs).to_be_visible()


def test_sign_in_is_a_pop_up_with_its_own_address(app: FirmFinds):
    app.open("/jobs")
    panel = app.page.locator("#past-searches-jobs")

    dialog = app.open_sign_in()
    expect(app.page).to_have_url(re.compile("/sign-in$"))
    expect(panel).to_be_visible()  # the page behind stays as it was

    dialog.get_by_role("button", name="Create an account").click()
    expect(app.page).to_have_url(re.compile("/create-account$"))

    app.page.go_back()
    expect(app.page).to_have_url(re.compile("/jobs$"))
    expect(app.page.locator("dialog[open]")).to_have_count(0)


def test_closing_sign_in_or_signing_in_returns_to_the_same_page(app: FirmFinds):
    app.open("/about")
    app.open_sign_in().get_by_role("button", name="Close").click()
    expect(app.page).to_have_url(re.compile("/about$"))
    expect(app.page.get_by_role("heading", name="How a brief is made")).to_be_visible()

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
    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))
    expect(app.tab("Research a company")).to_be_visible()


def test_a_signed_in_reader_who_opens_sign_in_goes_to_the_main_page(app: FirmFinds):
    app.open()
    app.sign_in()

    app.open("/sign-in")

    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))


def test_a_past_company_search_reopens_with_its_form_filled(app: FirmFinds):
    app.open("/companies")
    app.find_companies()
    panel = app.page.get_by_role("complementary", name="Your past searches")
    expect(panel.get_by_role("listitem")).to_contain_text("B2B SaaS · Minneapolis")

    app.page.reload()
    app.ready()
    panel.get_by_role("listitem").get_by_role("button").first.click()

    expect(app.page.locator("#panel-discover .company").first).to_be_visible()
    expect(app.page.get_by_label("Industry")).to_have_value("B2B SaaS")
    expect(app.page.get_by_label("Location")).to_have_value("Minneapolis")
    expect(app.page.locator("#panel-discover .notice").first).to_contain_text("Find companies")


def test_a_signed_in_reader_can_save_a_company_with_a_checked_website(app: FirmFinds):
    app.open("/companies")
    app.sign_in()
    app.find_companies()

    app.button("Save").first.click()

    expect(app.button("Saved ✓").first).to_be_visible()
    saved = app.page.get_by_role("complementary", name="Saved companies")
    expect(saved.get_by_role("listitem")).to_have_count(1)


def test_a_saved_company_in_the_side_bar_fills_research_without_starting_it(app: FirmFinds):
    app.open("/companies")
    app.find_companies()
    app.button("Save").first.click()
    saved = app.page.get_by_role("complementary", name="Saved companies")
    uses_before = app.uses_line.inner_text()

    saved.get_by_role("listitem").get_by_role("button").first.click()

    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))
    expect(app.page.get_by_label("Company name")).not_to_have_value("")
    expect(app.button("Research")).to_be_focused()
    expect(app.brief).to_be_hidden()
    assert app.uses_line.inner_text() == uses_before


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
    app.research()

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
    app.page.get_by_role("link", name="Go to FirmFinds").click()
    expect(app.tab("Research a company")).to_be_visible()


# ----- Phones -----


@pytest.fixture
def phone(app: FirmFinds) -> FirmFinds:
    app.page.set_viewport_size(PHONE)
    return app


def test_a_phone_can_research_and_nothing_scrolls_sideways(phone: FirmFinds):
    phone.open()
    expect(phone.page.get_by_role("tab", name="Research", exact=True)).to_be_visible()

    phone.research()

    assert phone.page.evaluate(SIDEWAYS_SCROLL) <= 0


def test_a_phone_fits_the_logo_and_sign_in_on_one_row(phone: FirmFinds):
    phone.open()

    logo = phone.page.get_by_role("img", name="FirmFinds").bounding_box()
    sign_in = phone.page.get_by_role("button", name="Sign in", exact=True).bounding_box()

    assert logo and logo["width"] > 0
    assert sign_in and sign_in["x"] + sign_in["width"] <= phone.page.viewport_size["width"]


def test_a_phone_finds_past_briefs_and_sections_in_the_menu(phone: FirmFinds):
    phone.open()
    phone.research()
    expect(phone.page.get_by_role("navigation", name="In this brief")).to_be_hidden()

    menu = phone.open_menu()
    menu.get_by_role("button", name="In this brief").click()
    menu.get_by_role("button", name="People to know").click()
    expect(phone.brief.get_by_role("heading", name="People to know")).to_be_focused()

    menu = phone.open_menu()
    menu.get_by_role("button", name="Your past briefs").click()
    menu.get_by_role("button", name="Acme", exact=False).first.click()
    expect(phone.page.get_by_text("Saved brief from")).to_be_visible()


# ----- The admin dashboard -----


def test_an_admin_opens_the_quality_dashboard(app: FirmFinds):
    app.site.admins.add(FakeSupabase.user_id(ME))
    app.open()
    app.sign_in()
    app.research()

    app.open_menu().get_by_role("button", name="Dashboard").click()

    dashboard = app.page.get_by_role("dialog", name="Quality dashboard")
    expect(dashboard.get_by_role("heading", name="Latest runs")).to_be_visible()
    expect(dashboard).to_contain_text("Acme")


def open_dashboard(app: FirmFinds, credits_left: int):
    app.site.admins.add(FakeSupabase.user_id(ME))
    app.site.credits_left = lambda: credits_left
    app.open()
    app.sign_in()
    app.open_menu().get_by_role("button", name="Dashboard").click()
    dashboard = app.page.get_by_role("dialog", name="Quality dashboard")
    expect(dashboard.get_by_role("heading", name="Limits right now")).to_be_visible()
    return dashboard


def test_the_dashboard_crosses_a_limit_that_is_stopping_people(app: FirmFinds):
    # Just above the reserve of 100: below the guests' line on any day of any month.
    dashboard = open_dashboard(app, credits_left=101)

    guests = dashboard.get_by_role("listitem").filter(has_text="Guests' share of credits")
    expect(guests).to_contain_text("✕")
    expect(guests).to_contain_text("Stopping people: Guests' share of credits Paused")
    everyone = dashboard.get_by_role("listitem").filter(has_text="Research for everyone")
    expect(everyone).to_contain_text("✓")


def test_the_dashboard_ticks_every_limit_while_none_stops_anyone(app: FirmFinds):
    dashboard = open_dashboard(app, credits_left=900)

    limits = dashboard.locator(".limit-checks li")
    expect(limits).to_have_count(5)
    expect(dashboard.locator(".limit-checks li.ok")).to_have_count(5)
    expect(dashboard).not_to_contain_text("✕")


def test_the_dashboard_is_not_offered_to_other_accounts(app: FirmFinds):
    app.open()
    app.sign_in()

    menu = app.open_menu()

    expect(menu.get_by_role("link", name="Settings")).to_be_visible()
    expect(menu.get_by_role("button", name="Dashboard")).to_have_count(0)
