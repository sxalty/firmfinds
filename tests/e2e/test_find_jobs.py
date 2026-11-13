"""Finding jobs: results, saving, researching the employer, and the empty and failed states."""

from collections.abc import Callable

from playwright.sync_api import expect

from firmfinds.jobs.finder import Found
from firmfinds.jobs.sources import JobSearchUnavailable
from tests.e2e.firmfinds_page import FirmFinds


def test_a_job_search_shows_cards_and_uses_nothing_from_the_hourly_limit(app: FirmFinds):
    app.open()

    app.find_jobs()

    card = app.panel("Find jobs").get_by_role("listitem").filter(has_text="Graduate Data Analyst")
    expect(card).to_contain_text("Northwind Analytics")
    expect(card).to_contain_text("$60,000–$70,000 a year")
    expect(card.get_by_role("link", name="Apply ↗")).to_have_attribute(
        "href", "https://himalayas.app/companies/northwind/jobs/1"
    )
    expect(app.uses_line).to_contain_text("3 of 3 uses left")


def test_the_form_asks_for_a_field_or_a_company(app: FirmFinds):
    app.open()
    app.open_tab("Find jobs")

    app.button("Find jobs").click()

    expect(app.error_in("Find jobs")).to_have_text(
        "Please fill in “Field or job title”, or a company."
    )


def test_researching_the_employer_starts_from_the_job_card(app: FirmFinds):
    app.open()
    app.find_jobs()

    app.button("Research Northwind Analytics →").click()

    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")
    expect(app.page.get_by_label("Company name")).to_have_value("Northwind Analytics")


def test_a_saved_job_survives_a_reload_and_can_be_removed(app: FirmFinds):
    app.open()
    app.find_jobs()
    app.button("Save job").click()
    expect(app.button("Saved ✓")).to_be_visible()

    app.open_saved_page()
    expect(app.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_visible()
    app.page.reload()
    expect(app.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_visible()

    app.button("Saved ✓").click()

    expect(app.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_hidden()


def test_a_saved_job_appears_in_the_left_side_bar_at_once(app: FirmFinds):
    app.open("/jobs")
    saved = app.page.get_by_role("complementary", name="Saved jobs")
    expect(saved).to_contain_text("Jobs you save appear here.")

    app.find_jobs()
    app.button("Save job").click()

    expect(saved.get_by_role("link", name="Graduate Data Analyst")).to_be_visible()
    app.button("Saved ✓").click()
    expect(saved).to_contain_text("Jobs you save appear here.")


def test_a_saved_job_follows_the_account_to_another_device(
    app: FirmFinds, second_device: Callable[[], FirmFinds]
):
    app.open()
    app.sign_in()
    app.find_jobs()
    app.button("Save job").click()
    expect(app.button("Saved ✓")).to_be_visible()

    other_device = second_device().open()
    other_device.sign_in()
    other_device.open_saved_page()

    expect(other_device.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_visible()
    expect(other_device.page.locator("#saved-jobs-where")).to_contain_text("Saved to your account")


def test_no_results_suggests_what_to_change(app: FirmFinds):
    app.site.find_jobs = lambda criteria: Found([], "Himalayas", "https://himalayas.app")
    app.open()

    app.find_jobs("Underwater welding")

    expect(app.page.get_by_role("heading", name="No jobs found")).to_be_visible()
    expect(app.panel("Find jobs")).to_contain_text("Try a broader field")


def test_a_job_board_outage_is_explained_in_plain_words(app: FirmFinds):
    def unavailable(criteria):
        raise JobSearchUnavailable("Couldn't reach the job listings right now.")

    app.site.find_jobs = unavailable
    app.open()

    app.find_jobs()

    expect(app.error_in("Find jobs")).to_contain_text("Couldn't reach the job listings right now.")
    expect(app.button("Find jobs")).to_be_enabled()


def test_each_tab_keeps_its_own_result(app: FirmFinds):
    app.open()
    app.research()
    app.find_jobs()
    expect(app.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_visible()

    app.open_tab("Research a company")
    expect(app.brief).to_be_visible()
    expect(app.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_hidden()

    app.open_tab("Find jobs")
    expect(app.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_visible()


def test_a_past_job_search_reopens_after_a_reload_without_a_new_search(app: FirmFinds):
    app.open("/jobs")
    panel = app.page.get_by_role("complementary", name="Your past searches")
    expect(panel).to_contain_text("Job searches you run appear here.")
    app.find_jobs()
    expect(panel.get_by_role("listitem")).to_have_count(1)
    real_search = app.site.find_jobs
    searches_after_this: list[object] = []
    app.site.find_jobs = lambda criteria: (
        searches_after_this.append(criteria) or real_search(criteria)
    )

    app.page.reload()
    app.ready()
    panel.get_by_role("listitem").get_by_role("button").first.click()

    expect(app.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_visible()
    expect(app.page.locator("#panel-jobs .notice").first).to_contain_text("Press Find jobs")
    assert searches_after_this == []

    panel.get_by_role("button", name="Delete the search").click()
    expect(panel).to_contain_text("Job searches you run appear here.")


def test_a_past_job_search_follows_the_account_to_another_device(
    app: FirmFinds, second_device: Callable[[], FirmFinds]
):
    app.open("/jobs")
    app.sign_in()
    app.find_jobs()
    panel = app.page.get_by_role("complementary", name="Your past searches")
    expect(panel.get_by_role("listitem")).to_have_count(1)

    other_device = second_device().open("/jobs")
    other_device.sign_in()
    other_panel = other_device.page.get_by_role("complementary", name="Your past searches")
    other_panel.get_by_role("listitem").get_by_role("button").first.click()

    expect(other_device.page.get_by_role("heading", name="Graduate Data Analyst")).to_be_visible()


def test_every_finished_tool_keeps_a_tick_on_its_tab(app: FirmFinds):
    app.open()
    app.research()
    app.find_jobs()
    expect(app.panel("Find jobs").get_by_role("listitem").first).to_be_visible()

    expect(app.tab("Research a company").locator(".tab-tick")).to_have_text("✓")
    expect(app.tab("Find jobs").locator(".tab-tick")).to_have_text("✓")
    app.open_tab("Research a company")
    expect(app.tab("Find jobs").locator(".tab-tick")).to_have_text("✓")
    expect(app.tab("Find companies").locator(".tab-tick")).to_have_count(0)
