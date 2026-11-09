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


def test_the_menu_opens_the_sample_brief(app: FirmFinds):
    app.open()

    app.open_menu().get_by_role("link", name="Sample brief").click()

    expect(app.page).to_have_url(re.compile("/sample$"))
    expect(app.page.get_by_role("heading", name="Datadog", exact=True)).to_be_visible()


def test_the_sample_brief_opens_without_spending_a_use(app: FirmFinds):
    app.open()

    app.page.get_by_role("link", name="See a sample brief").click()

    expect(app.page).to_have_url(re.compile("/sample$"))
    expect(app.page.get_by_role("heading", name="Datadog", exact=True)).to_be_visible()
    expect(app.page.get_by_role("heading", name="Financial transparency")).to_be_visible()
    expect(app.page.get_by_role("link", name="[6]", exact=True).first).to_be_visible()
    assert app.site.uses() == 0


@pytest.mark.parametrize(
    ("path", "heading"),
    [("/about", "About FirmFinds"), ("/legal", "Privacy and Terms"), ("/sample", "Datadog")],
)
def test_text_pages_keep_the_top_bar_and_leave_the_tabs_out(app: FirmFinds, path, heading):
    app.open(path)

    expect(app.page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
    expect(app.tab("Research a company")).to_be_hidden()
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(app.button("Find on this page")).to_be_visible()
    expect(app.open_menu().get_by_role("button", name="Settings")).to_be_visible()


def test_signing_in_works_from_a_text_page(app: FirmFinds):
    app.open("/about")

    app.sign_in()

    expect(app.page.get_by_role("heading", name="About FirmFinds")).to_be_visible()


def test_a_past_brief_opens_from_a_text_page(app: FirmFinds):
    app.open()
    app.research()
    app.open("/about")

    app.past_briefs.get_by_role("button", name="Acme").first.click()

    expect(app.page).to_have_url(re.compile(f"^{re.escape(app.site.url)}/$"))
    expect(app.brief).to_contain_text("Acme sells monitoring software.")
    expect(app.page.get_by_role("heading", name="How a brief is made")).to_have_count(0)

    app.page.go_back()
    expect(app.page.get_by_role("heading", name="How a brief is made")).to_be_visible()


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


def test_settings_follow_the_account(app: FirmFinds, second_device):
    app.open()
    app.sign_in()
    settings = app.open_settings()
    settings.get_by_role("radio", name="Dark").check()
    expect(app.page.locator("html")).to_have_attribute("data-theme", "dark")
    settings.get_by_role("button", name="Close").click()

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


def test_the_dashboard_is_not_offered_to_other_accounts(app: FirmFinds):
    app.open()
    app.sign_in()

    menu = app.open_menu()

    expect(menu.get_by_role("button", name="Settings")).to_be_visible()
    expect(menu.get_by_role("button", name="Dashboard")).to_have_count(0)
