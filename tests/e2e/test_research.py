"""Researching a company: from the form to a brief a reader can check, copy, and report."""

import re

from playwright.sync_api import expect

from tests.e2e.firmfinds_page import FirmFinds
from tests.fakes import FakeLLM


def test_a_guest_researches_a_company_and_gets_a_cited_brief(app: FirmFinds):
    app.open()
    expect(app.uses_line).to_contain_text("Guest: 3 of 3 uses left")

    app.research("Acme", "acme.example")

    for section in ("TL;DR", "Financial transparency", "People to know", "Sources"):
        expect(app.brief.get_by_role("heading", name=section, exact=True)).to_be_visible()
    expect(app.brief).to_contain_text("Acme sells monitoring software.")
    citation = app.brief.get_by_role("link", name="[1]", exact=True).first
    expect(citation).to_have_attribute("href", "https://acme.example")
    expect(app.page).to_have_title("Acme · FirmFinds")
    expect(app.uses_line).to_contain_text("Guest: 2 of 3 uses left")
    assert app.site.uses() == 1


def test_the_form_asks_for_a_company_name_and_spends_nothing(app: FirmFinds):
    app.open()

    app.button("Research").click()

    expect(app.error_in("Research a company")).to_have_text("Please fill in “Company name”.")
    expect(app.page.get_by_label("Company name")).to_be_focused()
    assert app.site.uses() == 0


def test_leaving_the_name_box_finds_the_website_before_any_research(app: FirmFinds):
    app.site.llm = FakeLLM(website_options={"Acme": [("Acme", "https://acme.example")]})
    app.open()

    app.page.get_by_label("Company name").fill("Acme")
    app.page.get_by_label("Company name").press("Tab")

    expect(app.panel("Research a company")).to_contain_text("✓ Found acme.example")
    expect(app.page.get_by_label("Company website")).to_have_value("acme.example")
    assert app.site.uses() == 0

    app.button("Research").click()
    app.expect_brief_for("Acme")


def test_pressing_enter_on_a_name_finds_the_website_and_waits(app: FirmFinds):
    app.site.llm = FakeLLM(website_options={"Acme": [("Acme", "https://acme.example")]})
    app.open()

    app.page.get_by_label("Company name").fill("Acme")
    app.page.get_by_label("Company name").press("Enter")

    expect(app.panel("Research a company")).to_contain_text("Then press Research again.")
    assert app.site.uses() == 0
    assert app.site.uses("lookup") == 1


def test_two_companies_with_one_name_ask_the_reader_which_one(app: FirmFinds):
    app.site.llm = FakeLLM(
        website_options={
            "Acme": [
                ("Acme Corp", "https://corp-one.example"),
                ("Acme Tools", "https://tools-two.example"),
            ]
        }
    )
    app.open()

    app.page.get_by_label("Company name").fill("Acme")
    app.page.get_by_label("Company name").press("Tab")
    expect(app.panel("Research a company")).to_contain_text("Several companies are called “Acme”")
    app.button("Acme Tools · ", exact=False).click()

    expect(app.page.get_by_label("Company website")).to_have_value("tools-two.example")


def test_a_misspelled_name_offers_the_company_it_probably_meant(app: FirmFinds):
    app.site.llm = FakeLLM(website_options={"Datadg": [("Datadog", "https://datadog.example")]})
    app.site.website_check = lambda name: "confirmed" if name == "Datadog" else "name_not_on_page"
    app.open()

    app.page.get_by_label("Company name").fill("Datadg")
    app.page.get_by_label("Company name").press("Tab")
    expect(app.panel("Research a company")).to_contain_text("Did you mean:")
    app.button("Datadog · datadog.example").click()

    expect(app.page.get_by_label("Company name")).to_have_value("Datadog")
    expect(app.page.get_by_label("Company website")).to_have_value("datadog.example")


def test_a_website_that_does_not_mention_the_company_is_flagged(app: FirmFinds):
    app.site.website_check = "name_not_on_page"
    app.open()

    app.submit_research("Acme", "wrong-company.example")

    expect(app.page.get_by_text("doesn't mention “Acme”").first).to_be_visible()


def test_the_example_link_fills_the_form(app: FirmFinds):
    app.site.llm = FakeLLM(website_options={"Datadog": [("Datadog", "https://datadoghq.example")]})
    app.open()

    app.button("Try an example: Datadog").click()

    expect(app.page.get_by_label("Company name")).to_have_value("Datadog")
    expect(app.page.get_by_label("Company website")).to_have_value("datadoghq.example")
    expect(app.button("Research")).to_be_focused()


def test_the_section_list_jumps_to_a_section(app: FirmFinds):
    app.open()
    app.research()

    outline = app.page.get_by_role("navigation", name="In this brief")
    outline.get_by_role("button", name="People to know").click()

    expect(app.brief.get_by_role("heading", name="People to know")).to_be_focused()
    expect(outline.get_by_role("button", name="People to know")).to_have_attribute(
        "aria-current", "true"
    )


def test_copy_text_gives_plain_text_that_keeps_its_citations(app: FirmFinds):
    app.page.add_init_script(
        "navigator.clipboard.writeText = async (text) => { window.copied = text; }"
    )
    app.open()
    app.research()

    app.button("Copy text").click()

    expect(app.button("Copied ✓")).to_be_visible()
    copied = app.page.evaluate("window.copied")
    assert "• " in copied and "[1]" in copied
    assert "**" not in copied and "## " not in copied


def test_download_pdf_prints_the_brief_under_the_company_name(app: FirmFinds):
    app.page.add_init_script("window.print = () => { window.printedAs = document.title; }")
    app.open()
    app.research("Acme Corp.")

    app.button("Download PDF").click()

    assert app.page.evaluate("window.printedAs") == "FirmFinds_Acme_Corp"


def test_a_reader_reports_a_wrong_line(app: FirmFinds):
    app.open()
    app.research()

    app.button("Report a problem").click()
    report = app.page.get_by_role("dialog", name="Report a problem")
    report.get_by_role("button", name="Send report").click()
    expect(report.get_by_role("alert")).to_have_text("Please choose the line that has the problem.")

    report.get_by_role("radio").first.check()
    report.get_by_role("radio", name="The fact is wrong").check()
    report.get_by_label("Anything else?").fill("This person left in 2025.")
    report.get_by_role("button", name="Send report").click()

    expect(report.get_by_role("status")).to_contain_text("Thanks.")
    [sent] = app.site.reports.rows
    assert sent["company"] == "Acme" and sent["reason"] == "wrong"
    assert sent["note"] == "This person left in 2025."


def test_a_note_appears_when_a_backup_model_wrote_part_of_the_brief(app: FirmFinds):
    class BackupLLM(FakeLLM):
        def backup_note(self) -> str:
            return "The main AI model was down, so a backup model wrote part of this brief."

    app.site.llm = BackupLLM()
    app.open()
    app.research()

    expect(app.brief.get_by_role("note")).to_contain_text("The main AI model was down")


def test_research_on_a_name_with_html_shows_it_as_text(app: FirmFinds):
    name = '<img src=x onerror="window.attacked=1">'
    app.open()

    app.submit_research(name)

    expect(app.page.get_by_role("heading", name="Researching", exact=False)).to_contain_text(name)
    assert app.page.evaluate("window.attacked") is None
    expect(app.page.locator("img[src=x]")).to_have_count(0)


def test_a_finished_run_keeps_a_time_beside_each_step(app: FirmFinds):
    app.open()
    app.research()

    panel = app.panel("Research a company")
    panel.get_by_role("button", name="Show the steps").click()

    times = panel.locator(".progress .step-time")
    expect(times.first).to_be_visible()
    assert all(re.fullmatch(r"<1s|\d+s|\d+m \d+s", text) for text in times.all_inner_texts())
    expect(panel.locator(".status-meter")).to_be_hidden()
    expect(panel.locator(".status-title")).to_contain_text("steps in")


def test_clear_empties_the_boxes_and_keeps_the_brief(app: FirmFinds):
    app.open()
    app.research("Acme", "acme.example")

    app.panel("Research a company").get_by_role("button", name="Clear").click()

    expect(app.page.get_by_label("Company name")).to_have_value("")
    expect(app.page.get_by_label("Company website")).to_have_value("")
    expect(app.page.get_by_label("Company name")).to_be_focused()
    expect(app.brief).to_contain_text("Acme sells monitoring software.")
