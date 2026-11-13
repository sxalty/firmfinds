"""Finding companies: from criteria to cards, and on to a brief, jobs, or a saved list."""

from pathlib import Path

from playwright.sync_api import expect

from tests.e2e.firmfinds_page import FirmFinds


def test_a_found_company_can_be_researched_in_one_press(app: FirmFinds):
    app.open()
    app.find_companies()
    expect(app.page.get_by_role("heading", name="Calabrio", exact=True)).to_be_visible()
    expect(app.page.get_by_role("heading", name="Jamf", exact=True)).to_be_visible()

    app.button("Research Calabrio →").click()

    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")
    expect(app.page.get_by_label("Company name")).to_have_value("Calabrio")
    app.expect_brief_for("Calabrio")
    assert app.site.uses() == 1
    assert app.site.uses("discover") == 1


def test_the_form_asks_for_what_is_missing(app: FirmFinds):
    app.open()
    app.open_tab("Find companies")

    app.button("Find companies").click()

    expect(app.error_in("Find companies")).to_have_text("Please fill in “Industry”.")
    assert app.site.uses("discover") == 0


def test_jobs_at_a_found_company_opens_find_jobs_for_it(app: FirmFinds):
    app.open()
    app.find_companies()

    app.button("Jobs at Jamf →").click()

    expect(app.tab("Find jobs")).to_have_attribute("aria-selected", "true")
    expect(app.panel("Find jobs").locator("#job-company")).to_have_value("Jamf")


def test_a_saved_company_is_listed_downloads_and_can_be_removed(app: FirmFinds):
    app.open()
    app.find_companies()
    app.button("Save").first.click()
    expect(app.button("Saved ✓").first).to_be_visible()

    app.open_saved_page()
    app.open_tab("Saved companies")
    expect(app.page.get_by_role("heading", name="Calabrio", exact=True)).to_be_visible()

    with app.page.expect_download() as download:
        app.button("Download as CSV").click()
    assert download.value.suggested_filename.endswith(".csv")
    assert "Calabrio" in Path(download.value.path()).read_text(encoding="utf-8-sig")

    app.button("Saved ✓").click()
    expect(app.page.get_by_role("heading", name="Calabrio", exact=True)).to_be_hidden()


def test_clear_in_find_jobs_forgets_the_found_companys_website(app: FirmFinds):
    app.open()
    app.find_companies()
    app.button("Jobs at Jamf →").click()
    jobs = app.panel("Find jobs")
    expect(jobs.locator("#job-company")).to_have_value("Jamf")

    jobs.get_by_role("button", name="Clear").click()

    expect(jobs.locator("#job-company")).to_have_value("")
    expect(jobs.locator("#job-website")).to_have_value("")
