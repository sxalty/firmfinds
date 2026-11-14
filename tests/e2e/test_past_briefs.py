"""Past briefs: kept in the browser for guests, with the account when signed in."""

from collections.abc import Callable

from playwright.sync_api import expect

from tests.e2e.firmfinds_page import FirmFinds, eventually
from tests.web.test_journeys import age_saved_brief


def saved_companies(app: FirmFinds) -> list[str]:
    return sorted(row["company"] for row in app.site.briefs.rows)


def overview_searched(app: FirmFinds) -> bool:
    """An update reuses the overview; only a full run searches for it again."""
    return any("products customers" in query for query in app.site.search.queries)


def test_a_guest_reopens_a_past_brief_after_reloading_for_free(app: FirmFinds):
    app.open()
    app.research()

    app.open()
    app.past_briefs.get_by_role("button", name="Acme").first.click()

    expect(app.brief).to_contain_text("Acme sells monitoring software.")
    expect(app.page.get_by_text("Saved brief from")).to_be_visible()
    assert app.site.uses() == 1


def test_a_guest_deletes_a_past_brief(app: FirmFinds):
    app.open()
    app.research()

    app.past_briefs.get_by_role("button", name="Delete the brief on Acme").click()

    expect(app.past_briefs.get_by_role("button", name="Acme")).to_have_count(0)
    app.open()
    expect(app.past_briefs.get_by_role("listitem")).to_have_count(1)  # only the AMD sample


# The AMD sample brief is a past brief like any other (2026-11-14).


def test_a_guests_first_past_brief_is_the_amd_sample_and_opens_for_free(app: FirmFinds):
    app.open()
    rows = app.past_briefs.get_by_role("listitem")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("AMD (Example)")
    expect(rows.first).to_contain_text("2026")

    app.past_briefs.get_by_role("button", name="AMD", exact=False).first.click()

    expect(app.brief.get_by_role("heading", name="AMD", exact=True)).to_be_visible()
    expect(app.page.get_by_text("Saved brief from")).to_be_visible()
    assert app.site.uses() == 0


def test_newer_briefs_push_the_sample_down_and_deleting_it_is_for_good(app: FirmFinds):
    app.open()
    app.research("Acme")

    rows = app.past_briefs.get_by_role("listitem")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Acme")
    expect(rows.last).to_contain_text("AMD (Example)")

    app.past_briefs.get_by_role("button", name="Delete the brief on AMD (Example)").click()
    expect(rows).to_have_count(1)
    app.open()
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Acme")


def test_a_guests_own_amd_brief_replaces_the_example(app: FirmFinds):
    app.open()

    app.research("AMD", "amd.example")

    rows = app.past_briefs.get_by_role("listitem")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("AMD")
    expect(rows.first).not_to_contain_text("(Example)")


def test_an_account_gets_the_sample_once_and_a_deleted_one_stays_gone(app: FirmFinds):
    app.open()
    app.sign_in()
    sample = app.past_briefs.get_by_role("button", name="Delete the brief on AMD (Example)")
    expect(sample).to_be_visible()

    sample.click()
    expect(app.past_briefs.get_by_text("Briefs you research appear here.")).to_be_visible()
    app.button("Log out").click()
    app.sign_in()

    expect(app.past_briefs.get_by_text("Briefs you research appear here.")).to_be_visible()
    expect(sample).to_have_count(0)
    assert app.site.briefs.rows == []


def test_researching_again_within_a_day_offers_the_brief_for_free(app: FirmFinds):
    app.open()
    app.research()

    app.submit_research("acme")
    expect(app.page.get_by_text("You researched Acme")).to_be_visible()
    app.button("Open it (free)").click()

    expect(app.brief).to_contain_text("Acme sells monitoring software.")
    assert app.site.uses() == 1


def test_a_reader_can_research_again_anyway(app: FirmFinds):
    app.open()
    app.research()

    app.submit_research("Acme")
    app.button("Research again anyway").click()

    expect(app.uses_line).to_contain_text("1 of 3 uses left")
    assert app.site.uses() == 2


def test_an_account_brief_opens_on_another_device_but_not_for_someone_else(
    app: FirmFinds, second_device: Callable[[], FirmFinds]
):
    app.open()
    app.sign_in()
    app.research()
    expect(app.past_briefs.get_by_role("button", name="Acme").first).to_be_visible()

    other_device = second_device().open()
    other_device.sign_in()
    other_device.past_briefs.get_by_role("button", name="Acme").first.click()
    expect(other_device.brief).to_contain_text("Acme sells monitoring software.")

    someone_else = second_device().open()
    someone_else.sign_in("someone.else@example.com")
    expect(someone_else.past_briefs).to_contain_text("Briefs you research appear here.")


def test_a_later_brief_is_an_update_that_marks_what_changed(app: FirmFinds):
    app.open()
    app.sign_in()
    app.research()
    age_saved_brief(app.site.briefs, days=3)
    full_searches = len(app.site.search.queries)
    app.site.search.queries.clear()

    app.open()
    app.research()

    expect(app.page.get_by_text("Updated from your")).to_be_visible()
    assert 0 < len(app.site.search.queries) < full_searches
    assert not overview_searched(app)
    assert saved_companies(app) == ["AMD", "Acme"]  # Acme's replaced; AMD's the sample

    age_saved_brief(app.site.briefs, days=3)  # so it could be updated again; Full must not
    app.site.search.queries.clear()
    app.button("Full research").click()
    expect(app.button("Full research")).to_be_hidden()
    app.expect_brief_for("Acme")
    expect(app.button("Full research")).to_be_hidden()
    assert overview_searched(app)


def test_signed_in_reader_deletes_all_briefs_after_confirming(app: FirmFinds):
    app.open()
    app.sign_in()
    app.research()

    settings = app.open_settings()
    settings.get_by_role("button", name="Delete all my briefs…").click()
    confirm = app.page.get_by_role("dialog", name="Delete all your briefs?")
    confirm.get_by_role("button", name="Cancel").click()
    assert saved_companies(app) == ["AMD", "Acme"]

    settings.get_by_role("button", name="Delete all my briefs…").click()
    confirm.get_by_role("button", name="Delete all briefs").click()

    eventually(lambda: app.site.briefs.rows == [])
    app.open()  # the sample isn't given again
    expect(app.past_briefs.get_by_text("Briefs you research appear here.")).to_be_visible(
        timeout=15_000
    )
