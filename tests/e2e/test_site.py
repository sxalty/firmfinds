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

    app.open_menu().get_by_role("button", name="About").click()

    about = app.page.get_by_role("dialog", name="About FirmFinds")
    expect(about.get_by_role("heading", name="How a brief is made")).to_be_visible()
    about.get_by_role("button", name="Close").click()
    expect(about).to_be_hidden()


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
