"""Settings in groups (2026-11-18: "looks primitive", "too empty"): Appearance with
high contrast, Motion, how prep sheets behave, and the reader's prep sheets."""

import re
from pathlib import Path

from playwright.sync_api import expect

from tests.e2e.firmfinds_page import ME, FirmFinds


def switch(settings, name: str):
    return settings.get_by_role("switch", name=name)


def test_settings_come_in_groups_with_choices_and_switches(app: FirmFinds):
    app.open()
    settings = app.open_settings()

    # Screen readers still hear the title as the view's main heading (not an h1 tag since
    # 2026-12-03, so search engines count one h1 a page).
    expect(settings.get_by_role("heading", level=1)).to_have_text("Settings")
    groups = settings.get_by_role("heading", level=2)
    expect(groups).to_have_text(["Appearance", "Motion", "Prep sheets", "Your prep sheets"])
    for name in ("High contrast", "Reduce motion", "Source previews", "Open sources in a new tab"):
        expect(switch(settings, name)).to_be_visible()
    expect(settings.get_by_role("radio", name="Markdown")).to_be_visible()
    expect(settings.get_by_role("button", name="Download")).to_be_visible()


def test_high_contrast_and_reduce_motion_apply_at_once_and_stay(app: FirmFinds):
    app.open()
    settings = app.open_settings()
    root = app.page.locator("html")
    muted = "getComputedStyle(document.documentElement).getPropertyValue('--muted')"
    before = app.page.evaluate(muted)

    switch(settings, "High contrast").check()
    switch(settings, "Reduce motion").check()

    expect(root).to_have_attribute("data-contrast", "more")
    expect(root).to_have_attribute("data-motion", "reduce")
    assert app.page.evaluate(muted) != before
    app.page.reload()
    expect(root).to_have_attribute("data-contrast", "more")
    expect(switch(settings, "Reduce motion")).to_be_checked()


def test_reduce_motion_stops_the_lens_on_the_dots(app: FirmFinds):
    app.open()
    switch(app.open_settings(), "Reduce motion").check()
    app.open("/")
    canvas = app.page.locator(".home-landing canvas.band-dots")
    app.page.mouse.move(1, 1)
    app.page.wait_for_timeout(300)
    still = canvas.evaluate("c => c.toDataURL()")

    box = app.page.locator(".home-landing").bounding_box()
    assert box
    for step in range(6):
        app.page.mouse.move(box["x"] + 60 + step * 8, box["y"] + 120 + step * 6)
    app.page.wait_for_timeout(600)

    assert canvas.evaluate("c => c.toDataURL()") == still


def test_copy_text_as_markdown_keeps_headings(app: FirmFinds):
    app.open()
    app.open_settings().get_by_role("radio", name="Markdown").check()
    app.build_sheet()
    app.page.evaluate("navigator.clipboard.writeText = async (text) => { window.copied = text; }")

    app.panel.get_by_role("button", name="Copy text").click()

    copied = app.page.evaluate("window.copied")
    assert copied.startswith("# ") and "\n## " in copied


def test_sources_can_open_in_the_same_tab_and_previews_can_be_off(app: FirmFinds):
    app.open()
    settings = app.open_settings()
    switch(settings, "Open sources in a new tab").uncheck()
    switch(settings, "Source previews").uncheck()
    app.build_sheet()

    citation = app.pack.locator("a.citation").first
    expect(citation).not_to_have_attribute("target", re.compile("."))
    citation.hover()
    app.page.wait_for_timeout(700)  # past the preview's delay
    expect(app.page.get_by_role("tooltip")).to_be_hidden()

    switch(app.open_settings(), "Open sources in a new tab").check()
    app.open("/")
    app.prep_packs.get_by_role("button", name=re.compile("^Data Analyst Intern")).click()
    expect(app.pack.locator("a.citation").first).to_have_attribute("target", "_blank")


def test_download_all_gives_one_markdown_file_of_every_sheet(app: FirmFinds):
    app.open()
    app.build_sheet()
    settings = app.open_settings()

    with app.page.expect_download() as download:
        settings.get_by_role("button", name="Download").click()

    assert download.value.suggested_filename == "FirmFinds_prep_sheets.md"
    text = Path(download.value.path()).read_text(encoding="utf-8")
    assert text.startswith("# Data Analyst Intern at Acme")
    expect(settings.get_by_role("status")).to_have_text("Downloaded 1 prep sheet.")


def test_an_account_with_many_sheets_downloads_every_one(app: FirmFinds):
    # Audit, 2026-11-20: each sheet was its own request, and the 30th was refused.
    account = app.site.auth.user_id(ME)
    for n in range(35):
        sheet = {"company": f"Company {n}", "role": "Intern", "markdown": f"# Sheet {n}\n"}
        app.site.packs.save(account, f"https://jobs.example/{n}", sheet)
    app.open()
    app.sign_in()
    settings = app.open_settings()

    with app.page.expect_download() as download:
        settings.get_by_role("button", name="Download").click()

    text = Path(download.value.path()).read_text(encoding="utf-8")
    assert text.count("# Sheet ") == 35
    expect(settings.get_by_role("status")).to_have_text("Downloaded 35 prep sheets.")


def test_download_all_with_no_sheets_says_so(app: FirmFinds):
    app.open()
    settings = app.open_settings()

    settings.get_by_role("button", name="Download").click()

    expect(settings.get_by_role("status")).to_have_text("There are no prep sheets to download yet.")


def test_on_a_small_phone_each_choice_row_stays_one_row(app: FirmFinds):
    """On a 375-pixel phone, "Dark" fell onto a second row under "Match my device" and
    "Light" (seen 2026-11-19); at the largest text size too."""
    app.page.set_viewport_size({"width": 375, "height": 740})
    app.open()
    settings = app.open_settings()
    settings.get_by_role("radio", name="Largest").check()

    for group in settings.locator(".segmented").all():
        tops = {
            round(box["y"])
            for box in (s.bounding_box() for s in group.locator(".segment").all())
            if box
        }
        assert len(tops) == 1, f"{group.inner_text()!r} spans {len(tops)} rows"
    overflow = app.page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow == 0
