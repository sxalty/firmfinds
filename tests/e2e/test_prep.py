"""Prep for a job in a real browser: paste a link or a whole posting into its one big box,
see the prep sheet ("pack" in the code), copy a detail, reopen it for free."""

import json
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import expect

from firmfinds.core.models import Brief
from firmfinds.messages import BUSY, BUSY_ON_NETWORK, READ_AGAIN
from firmfinds.prep.posting import PostingFields
from tests.e2e.firmfinds_page import FirmFinds, eventually
from tests.fakes import INVENTED_TALKING_POINT, FakeLLM, posting_text

POSTINGS = Path(__file__).parent.parent / "prep" / "postings"
DISCORD_LINK = "https://job-boards.greenhouse.io/discord/jobs/8927168002"
DISCORD_API = (
    "https://boards-api.greenhouse.io/v1/boards/discord/jobs/8927168002?pay_transparency=true"
)
ROLE = "Account Executive, Mobile Gaming"
# What a candidate is asked first, then the company snapshot.
SECTIONS = [
    "The job",
    "Why this company",
    "What they value",
    "How they interview",
    "Questions they may ask you",
    "Questions for a recruiter",
    "Questions for a hiring manager",
    "Company snapshot",
    "People to know",
    "Reliability notes",
    "Sources",
]


def with_discord(app: FirmFinds) -> FirmFinds:
    """A site whose Greenhouse has a saved copy of Discord's real posting."""
    posting = json.loads((POSTINGS / "greenhouse_discord.json").read_text())
    app.site.job_boards[DISCORD_API] = posting
    app.site.llm.posting_fields = PostingFields(skills=["negotiation", "COBOL"])
    return app


class WriterWaits(FakeLLM):
    """An AI whose brief writer waits until the test lets it go: a sheet still being built."""

    def __init__(self) -> None:
        super().__init__()
        self.go = threading.Event()

    def structured(self, schema, system, user, step):
        if schema is Brief:
            self.go.wait(15)
        return super().structured(schema, system, user, step)


def acme_is_known(app: FirmFinds) -> FirmFinds:
    """A site where the lookup finds Acme's website by itself, so no website box shows."""
    app.site.llm.website_options = {"Acme": [("Acme", "https://acme.example")]}
    return app


def build_discord_pack(app: FirmFinds) -> None:
    with_discord(app).open("/")
    app.prep(DISCORD_LINK, website="discord.example")
    app.expect_pack()


def test_paste_a_link_and_get_the_pack_for_one_use(app: FirmFinds):
    build_discord_pack(app)

    headings = app.pack.get_by_role("heading", level=2)
    expect(headings).to_have_text(SECTIONS)
    job = app.pack.locator("ul").first
    expect(job).to_contain_text(f"Role: {ROLE}")
    expect(job).to_contain_text("Team: Advertising Solutions")
    expect(job).to_contain_text("Pay: $272,000–$306,000 a year")
    expect(job).not_to_contain_text("Deadline")
    expect(app.pack).to_contain_text("The posting doesn't say: deadline.")
    expect(job).to_contain_text("Skills: negotiation")
    expect(job).not_to_contain_text("COBOL")  # the AI's skill the posting doesn't state
    expect(app.pack).to_contain_text("Acme sells monitoring software.")  # the fake brief's line
    expect(app.pack.locator("a.citation").first).to_be_visible()
    expect(app.pack).not_to_contain_text(INVENTED_TALKING_POINT)
    assert app.site.uses() == 1


def test_the_posting_is_shown_as_read_before_the_pack_is_built(app: FirmFinds):
    """With no website given and none found, the run stops after reading: no use is spent."""
    with_discord(app).open("/")
    website = app.page.get_by_label("Employer's website")
    expect(website).to_be_hidden()  # only asked for when it can't be found

    app.prep(DISCORD_LINK)

    read = app.page.locator("#prep-job")
    expect(read).to_contain_text("Read from Greenhouse")
    expect(read).to_contain_text(f"Role: {ROLE}")
    expect(read).to_contain_text("Company: Discord")
    expect(read).not_to_contain_text("Deadline:")
    expect(read).to_contain_text("The posting doesn't say: deadline.")
    expect(app.page.locator("#prep-lookup")).to_contain_text("Couldn't find a website")
    expect(website).to_be_visible()
    assert app.site.uses() == 0

    app.page.get_by_label("Employer's website").fill("discord.example")
    app.button("Build prep sheet").click()
    app.expect_pack()
    assert app.site.uses() == 1 and app.site.uses("lookup") == 2  # the posting, the website


def test_a_posting_the_server_forgot_is_read_again_on_the_next_press(app: FirmFinds):
    """The server forgets read postings when it restarts: the first press says so and costs
    no use, and the next press reads the posting again and builds the sheet."""
    with_discord(app).open("/")
    app.prep(DISCORD_LINK)
    expect(app.page.get_by_label("Employer's website")).to_be_visible()

    app.site.forget_postings()
    app.page.get_by_label("Employer's website").fill("discord.example")
    app.button("Build prep sheet").click()
    expect(app.page.locator("#prep-form-error")).to_have_text(READ_AGAIN)
    assert app.site.uses() == 0

    app.button("Build prep sheet").click()
    app.expect_pack()
    assert app.site.uses() == 1 and app.site.uses("lookup") == 3  # read twice, one website


def test_a_company_chosen_for_a_forgotten_posting_is_still_used_after_reading_it_again(
    app: FirmFinds,
):
    app.site.llm.website_options = {
        "Acme": [("Acme Software", "https://acme.example"), ("Acme Anvils", "https://acme.test")]
    }
    app.open("/")
    app.prep(posting_text())
    app.button("Acme Anvils", exact=False).click()

    app.site.forget_postings()
    app.button("Build prep sheet").click()
    expect(app.page.locator("#prep-form-error")).to_have_text(READ_AGAIN)
    app.button("Build prep sheet").click()

    app.expect_pack()
    expect(app.pack).to_contain_text("acme.test")  # not asked which Acme again


def test_a_shared_company_name_asks_which_one_then_builds(app: FirmFinds):
    app.site.llm.website_options = {
        "Acme": [("Acme Software", "https://acme.example"), ("Acme Anvils", "https://acme.test")]
    }
    app.open("/")

    app.prep(posting_text())
    app.button("Acme Anvils", exact=False).click()
    expect(app.page.locator("#prep-lookup")).to_contain_text("Using acme.test")
    app.button("Build prep sheet").click()

    app.expect_pack()
    expect(app.pack.get_by_role("heading", level=1)).to_have_text("Data Analyst Intern at Acme")
    expect(app.pack).to_contain_text("acme.test")
    expect(app.pack).to_contain_text(
        "The posting doesn't say: team, skills, pay, location, deadline."
    )


def test_a_detail_copies_itself_when_clicked(app: FirmFinds):
    build_discord_pack(app)
    app.page.evaluate("navigator.clipboard.writeText = async (text) => { window.copied = text; }")

    pay = app.pack.get_by_role("button", name="$272,000–$306,000 a year")
    # A click scrolls a button out from under the fixed top bar first, and any scroll hides
    # the tip: put it mid-screen and wait until the page is still, then click.
    pay.evaluate("button => button.scrollIntoView({ block: 'center' })")
    app.wait_until_still()
    pay.click()
    assert app.page.evaluate("window.copied") == "$272,000–$306,000 a year"
    expect(app.page.get_by_text("Copied ✓")).to_be_visible()

    app.pack.get_by_role("button", name=ROLE).click()
    assert app.page.evaluate("window.copied") == ROLE
    # The posting's link is only a link.
    expect(app.pack.get_by_role("link", name="Open the posting")).to_be_visible()
    expect(app.pack.get_by_role("button", name="Copy link")).to_have_count(0)


def test_a_sheet_saved_with_a_copy_link_button_shows_the_link_alone(app: FirmFinds):
    app.open("/")
    saved = (
        f'<ul><li><strong>Link:</strong> <a href="{DISCORD_LINK}">Open the posting</a> · '
        f'<button type="button" class="copy" data-copy="{DISCORD_LINK}">Copy link</button></li>'
        '<li><strong>Pay:</strong> <button type="button" class="copy" data-copy="$5">$5</button>'
        "</li></ul>"
    )
    shown = app.page.evaluate(
        "(html) => { const div = document.createElement('div');"
        " div.append(cleanBrief(html)); return div.innerHTML; }",
        saved,
    )
    assert "Copy link" not in shown and "·" not in shown
    assert 'data-copy="$5"' in shown  # the job's details still copy


def test_copy_text_gives_the_whole_pack_as_plain_text(app: FirmFinds):
    build_discord_pack(app)
    app.page.evaluate("navigator.clipboard.writeText = async (text) => { window.copied = text; }")

    app.panel.get_by_role("button", name="Copy text").click()

    copied = app.page.evaluate("window.copied")
    assert copied.startswith(f"{ROLE} at Discord")
    assert "• Pay: $272,000–$306,000 a year" in copied and "**" not in copied
    assert "Questions for a hiring manager" in copied and "[1]" in copied


def test_a_guest_reopens_a_sheet_for_free_after_reloading_and_there_is_no_star(
    app: FirmFinds,
):
    build_discord_pack(acme_is_known(app))
    app.prep(posting_text())
    rows = app.prep_packs.get_by_role("listitem")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Data Analyst Intern · Acme")  # the newest

    app.open("/")
    expect(rows.last).to_contain_text(f"{ROLE} · Discord")
    rows.last.get_by_role("button", name=re.compile(f"^{re.escape(ROLE)}")).click()

    expect(app.pack.get_by_role("heading", level=1)).to_have_text(f"{ROLE} at Discord")
    expect(app.page.get_by_text("Saved prep sheet from")).to_be_visible()
    expect(app.page.locator("#saved-packs-where")).to_contain_text("keeps your newest 12")
    # Saved sheets have no star.
    panel = app.panel
    expect(panel.get_by_role("button", name=re.compile("Star"))).to_have_count(0)
    expect(app.prep_packs.get_by_role("button", name=re.compile("Star"))).to_have_count(0)
    for place in (panel, app.prep_packs):
        expect(place).not_to_contain_text("☆")
    assert app.site.uses() == 2  # the two sheets built; reopening used none
    # The token to claim a sheet for an account isn't kept with it.
    kept = "JSON.parse(localStorage.getItem('firmfinds.prepPacks')).map((p) => 'claim' in p)"
    assert app.page.evaluate(kept) == [False, False]


def test_a_guest_deletes_a_pack_and_then_all_of_them(app: FirmFinds):
    build_discord_pack(acme_is_known(app))
    app.prep(posting_text())
    rows = app.prep_packs.get_by_role("listitem")
    expect(rows).to_have_count(2)  # "ready" is already on screen from the first pack

    app.prep_packs.get_by_role("button", name="Delete the prep sheet for Data Analyst").click()
    expect(rows).to_have_count(1)
    app.prep(posting_text(role="Marketing Intern"))
    expect(rows).to_have_count(2)
    app.prep_packs.get_by_role("button", name="Delete all").click()
    app.page.get_by_role("button", name="Delete all prep sheets").click()

    expect(rows).to_have_count(0)
    expect(app.prep_packs).to_contain_text("Prep sheets you build appear here.")


def test_an_accounts_sheets_follow_it_to_another_device(
    app: FirmFinds, second_device: Callable[[], FirmFinds]
):
    with_discord(app).open("/")
    app.sign_in()
    app.prep(DISCORD_LINK, website="discord.example")
    app.expect_pack()
    eventually(lambda: len(app.site.packs.rows) == 1)

    other = second_device().open("/")
    expect(other.prep_packs.get_by_role("listitem")).to_have_count(0)  # a guest there
    other.sign_in()
    row = other.prep_packs.get_by_role("listitem")
    expect(row).to_have_count(1)
    row.get_by_role("button", name=re.compile(f"^{re.escape(ROLE)}")).click()

    expect(other.pack).to_contain_text("Pay: $272,000–$306,000 a year")
    assert app.site.uses() == 1
    # The company's brief was saved like any brief's.
    assert "Discord" in [row["company"] for row in app.site.briefs.rows]


def test_opening_a_saved_sheet_while_another_is_built_keeps_its_progress_in_view(
    app: FirmFinds,
):
    """Regression: opening a saved sheet hid the running build's steps, so the page seemed
    stuck until the new sheet replaced it."""
    build_discord_pack(app)
    writer = app.site.llm = WriterWaits()
    acme_is_known(app).prep(posting_text())
    writing = app.page.locator(".step-label", has_text="Writing the brief")
    expect(writing).to_be_visible()

    app.page.mouse.wheel(0, 600)  # as a visitor would, so the side panel moves up into view
    open_saved(app, ROLE)

    expect(writing).to_be_visible()
    writer.go.set()
    expect(app.pack.get_by_role("heading", level=1)).to_contain_text("Data Analyst Intern")


def test_logging_out_leaves_none_of_the_accounts_sheet_on_screen(app: FirmFinds):
    """Regression: after Log out the account's sheet stayed open, and the next person at a
    shared computer could read or copy it."""
    with_discord(app).open("/")
    app.sign_in()
    app.prep(DISCORD_LINK, website="discord.example")
    app.expect_pack()

    app.button("Log out").click()

    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(app.page.get_by_text(ROLE)).to_have_count(0)
    expect(app.prep_packs.get_by_role("listitem")).to_have_count(0)


def test_the_form_stays_busy_while_the_website_is_found(app: FirmFinds):
    """Regression: the button came back between reading the posting and finding the
    website, so a second press started a second build, refused as one already running."""
    held = []
    app.page.route("**/api/website?*", lambda route: held.append(route))
    acme_is_known(app).open("/")
    app.prep(posting_text())
    expect(app.page.get_by_text("Finding the company's website…")).to_be_visible()

    form = app.page.locator("#prep-form")
    for name in ("Working…", "Clear", re.compile("^Try an example")):
        expect(form.get_by_role("button", name=name)).to_be_disabled()
    held[0].continue_()

    app.expect_pack()
    expect(form.get_by_role("button", name="Build prep sheet")).to_be_enabled()
    expect(form.get_by_role("alert")).to_be_hidden()
    assert app.site.uses() == 1


@pytest.mark.parametrize("leave", ["reload", "go elsewhere and back"])
def test_a_sheet_left_while_it_was_built_arrives_when_the_page_is_back_for_one_use(
    app: FirmFinds, leave
):
    """Regression: reloading, or following a link on the page, while the sheet was built
    lost it though its use was spent, and the page said to try again, spending another."""
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()
    app.page.wait_for_timeout(3000)  # the brief has been written for 3 seconds

    if leave == "reload":
        app.page.reload()
    else:
        app.page.goto(f"{app.site.url}/about")
        expect(app.page).to_have_url(re.compile("/about$"))
        app.page.go_back()
    preparing = app.page.get_by_role("heading", name=f"Preparing for {ROLE} at Discord")
    expect(preparing).to_be_visible()
    # Not a page that looks stuck: the steps so far are back, the brief still being written,
    # with its clock counted from when it began, not from the reload.
    writing = app.page.locator("li.active", has_text="Writing the brief")
    expect(writing.locator(".step-time")).to_have_text(re.compile(r"^([3-9]|\d{2,})s$"))
    expect(app.page.locator("li.done", has_text="Searching the web")).to_be_visible()
    assert app.page.locator("#prep-progress li").count() >= 4
    writer.go.set()

    app.expect_pack()
    expect(app.pack.get_by_role("heading", level=1)).to_have_text(f"{ROLE} at Discord")
    expect(app.prep_packs.get_by_role("listitem")).to_have_count(1)
    assert app.site.uses() == 1
    app.page.reload()  # once here, it isn't picked up again
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    expect(preparing).to_have_count(0)


def test_a_sheet_built_while_the_visitor_reads_about_shows_on_the_home_page_after(
    app: FirmFinds,
):
    """Regression: a sheet that finished while the visitor was on About was filed away
    there, unseen, and the home page they came back to showed nothing of it."""
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()
    app.page.goto(f"{app.site.url}/about")
    expect(app.page).to_have_url(re.compile("/about$"))
    writer.go.set()
    # The sheet is ready at the server while the visitor is still on About.
    token = app.page.evaluate("JSON.parse(localStorage.getItem('firmfinds.run')).token")
    app.page.wait_for_function(
        """async (token) => (await fetch(`/api/prep/run/${token}`)).status === 200""",
        arg=token,
    )
    app.page.wait_for_timeout(4000)  # longer than the page's 3-second check for the outcome

    app.page.goto(f"{app.site.url}/")
    app.expect_pack()
    expect(app.pack.get_by_role("heading", level=1)).to_have_text(f"{ROLE} at Discord")
    assert app.site.uses() == 1


def test_a_sheet_picked_up_after_it_was_built_shows_how_long_it_took_not_the_time_away(
    app: FirmFinds,
):
    """Regression: a tab closed while its sheet was built and opened again once it was ready
    counted the time away too ("17 steps in 143s" for a sheet built in 87 s)."""
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    began = time.monotonic()
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()
    back = FirmFinds(app.page.context.new_page(), app.site)
    app.page.close()
    writer.go.set()
    held = app.site.server.run_results.kept.values
    eventually(lambda: any(value["outcome"] for _, value in held()))
    took = time.monotonic() - began
    time.sleep(5)  # away after it was ready

    back.open("/")
    back.expect_pack()
    title = back.page.get_by_role("heading", name="Your prep sheet is ready").inner_text()
    shown = int(re.search(r"steps in (\d+)s", title)[1])
    assert shown <= took + 1


def test_a_second_tab_refused_while_a_sheet_is_built_leaves_the_first_tabs_sheet_to_come(
    app: FirmFinds,
):
    """Regression: the refused tab forgot the sheet the first tab was building, so reloading
    the first tab lost it though its use was spent."""
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    other = FirmFinds(app.page.context.new_page(), app.site).open("/")  # open before it
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()

    acme_is_known(other).prep(posting_text())
    expect(other.page.locator("#prep-form-error")).to_have_text(BUSY_ON_NETWORK)

    app.page.reload()
    expect(app.page.get_by_role("heading", name=f"Preparing for {ROLE} at Discord")).to_be_visible()
    writer.go.set()
    app.expect_pack()
    expect(app.pack.get_by_role("heading", level=1)).to_have_text(f"{ROLE} at Discord")
    expect(app.prep_packs.get_by_role("listitem")).to_have_count(1)
    assert app.site.uses() == 1


def test_an_account_building_on_another_device_is_told_so(
    app: FirmFinds, second_device: Callable[[], FirmFinds]
):
    """Regression: the server's refusal matched the page's own message word for word, and
    the page cleared that when the press ended, so nothing said why nothing happened."""
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    app.sign_in()
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()

    other = second_device().open("/")
    other.sign_in()
    acme_is_known(other).prep(posting_text())
    expect(other.button("Build prep sheet")).to_be_enabled()  # the press has ended
    expect(other.page.locator("#prep-form-error")).to_have_text(BUSY)
    writer.go.set()
    app.expect_pack()
    assert app.site.uses() == 1


def test_an_accounts_sheet_being_built_does_not_reach_whoever_uses_the_page_after_log_out(
    app: FirmFinds,
):
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    app.sign_in()
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()

    app.button("Log out").click()
    expect(app.page.locator("#sign-in-button")).to_be_visible()
    writer.go.set()

    eventually(lambda: len(app.site.packs.rows) == 1)  # saved to the account, as always
    expect(app.page.get_by_role("heading", name=re.compile("^Preparing for"))).to_have_count(0)
    expect(app.page.get_by_text(ROLE)).to_have_count(0)


def test_a_guest_who_signs_in_while_the_sheet_is_built_finds_it_saved_to_the_account(
    app: FirmFinds, second_device: Callable[[], FirmFinds]
):
    """Regression: the sheet showed but was saved nowhere. The run began as a
    guest's, so the server didn't save it, and the page keeps sheets in the browser only
    for guests."""
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()
    app.sign_in()
    writer.go.set()

    app.expect_pack()
    row = app.prep_packs.get_by_role("listitem")
    expect(row).to_have_count(1)
    expect(row).to_contain_text(f"{ROLE} · Discord")
    expect(app.page.locator("#prep-result").get_by_role("alert")).to_have_count(0)
    other = second_device().open("/")
    other.sign_in()
    expect(other.prep_packs.get_by_role("listitem")).to_have_count(1)
    assert app.site.uses() == 1


def test_a_sheet_that_cannot_be_claimed_after_signing_in_says_how_to_keep_it(app: FirmFinds):
    writer = app.site.llm = WriterWaits()
    with_discord(app).open("/")
    app.prep(DISCORD_LINK, website="discord.example")
    expect(app.page.locator(".step-label", has_text="Writing the brief")).to_be_visible()
    app.sign_in()
    app.page.route("**/api/prep-packs/claim", lambda route: route.fulfill(status=503))
    writer.go.set()

    app.expect_pack()
    expect(app.page.locator("#prep-result").get_by_role("alert")).to_have_text(
        "This prep sheet couldn't be saved to your account. Copy or download it to keep it."
    )
    expect(app.prep_packs.get_by_role("listitem")).to_have_count(0)


def test_a_link_that_cannot_be_read_says_so_and_pasted_text_works(app: FirmFinds):
    app.site.llm.posting_fields = PostingFields(
        company="Acme", role="Perception Intern", pay="$38 - $45 per hour", skills=["ROS"]
    )
    acme_is_known(app).open("/")

    app.prep("https://www.linkedin.com/jobs/view/123")
    expect(app.error).to_contain_text("paste it instead")
    assert app.site.uses() == 0

    text = posting_text(role="Perception Intern") + "Pay: $38 - $45 per hour. We use ROS daily."
    app.prep(text)
    app.expect_pack()

    expect(app.pack).to_contain_text("Pay: $38–$45 an hour")
    expect(app.pack).to_contain_text("Skills: ROS")
    expect(app.pack).to_contain_text("Read from the pasted text.")


JOB_PAGE = "https://careers.acme.example/jobs/42"


def job_page_naming(website: str) -> str:
    """A careers page whose job block names the employer's own website, as many do."""
    block = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Data Analyst Intern",
        "hiringOrganization": {"@type": "Organization", "name": "Acme", "sameAs": website},
        "description": f"<p>{posting_text()}</p>",
    }
    return (
        '<html><head><script type="application/ld+json">'
        f"{json.dumps(block)}</script></head><body><h1>Data Analyst Intern</h1></body></html>"
    )


def expect_website_refused(app: FirmFinds, box) -> None:
    """The refusal right under the website box, holding the refused site, in view where the
    reader typed it (below the landing, it could go unseen), and nothing
    shown as a run that didn't start."""
    message = app.page.locator("#prep-lookup")
    expect(message).to_contain_text("doesn't mention")
    expect(message).to_be_in_viewport()
    expect(box).to_have_value("wrong.example")
    expect(box).to_have_attribute("aria-invalid", "true")
    expect(box).to_be_focused()
    expect(app.page.locator(".home-page .status")).to_be_hidden()
    expect(app.page.locator(".home-page .error-box")).to_be_hidden()


@pytest.mark.parametrize("width, height", [(1280, 720), (390, 844)])  # a laptop, a phone
def test_a_typed_website_that_is_not_the_companys_costs_no_use(app: FirmFinds, width, height):
    # Regression: each try with a wrong website cost one of the hour's uses.
    app.page.set_viewport_size({"width": width, "height": height})
    app.site.wrong_websites.add("wrong.example")
    app.open("/")

    # Nothing finds Zenith's website by itself, so the page asks for it.
    app.prep(posting_text("Zenith"), website="wrong.example")

    box = app.page.get_by_label("Employer's website")
    expect_website_refused(app, box)
    assert app.site.uses() == 0

    box.fill("zenith.example")
    app.button("Build prep sheet").click()
    app.expect_pack()
    assert app.site.uses() == 1


def test_a_website_named_by_the_posting_can_be_cleared_when_it_is_not_the_companys(
    app: FirmFinds,
):
    # Regression: a website from the posting's own page left no box to correct it,
    # so pressing the button again repeated the refusal.
    app.site.wrong_websites.add("wrong.example")
    app.site.job_pages[JOB_PAGE] = job_page_naming("https://wrong.example")
    acme_is_known(app).open("/")

    app.prep(JOB_PAGE)

    box = app.page.get_by_label("Employer's website")
    expect_website_refused(app, box)
    box.fill("")  # cleared: the company's website is looked up instead
    app.button("Build prep sheet").click()
    app.expect_pack()
    assert app.site.uses() == 1


def test_an_empty_box_or_a_company_name_alone_is_asked_for_again(app: FirmFinds):
    """A company and a role alone would give a pack with no job in it."""
    app.open("/")

    app.button("Build prep sheet").click()
    expect(app.error).to_contain_text("Paste the job's link")
    app.prep("Nvidia Software Engineering Intern")
    expect(app.error).to_contain_text("too short to be a posting")
    assert app.site.uses() == 0 and app.site.uses("lookup") == 0


def test_a_posting_that_names_no_company_says_so(app: FirmFinds):
    app.open("/")

    app.prep(posting_text().replace("Company: Acme\n", ""))

    expect(app.error).to_contain_text("doesn't name the company")
    assert app.site.uses() == 0


def test_text_from_a_posting_never_runs_as_part_of_the_page(app: FirmFinds):
    acme_is_known(app).open("/")

    app.prep(posting_text(role="<img src=x onerror=window.hacked=1> Intern"))
    app.expect_pack()

    expect(app.pack).to_contain_text("<img src=x onerror=window.hacked=1> Intern")
    assert app.page.evaluate("window.hacked") is None
    assert app.pack.locator("img").count() == 0


def test_clear_empties_the_boxes_and_keeps_the_pack(app: FirmFinds):
    build_discord_pack(app)

    app.panel.get_by_role("button", name="Clear").click()

    expect(app.page.get_by_label("The job")).to_have_value("")
    expect(app.page.get_by_label("Employer's website")).to_be_hidden()
    expect(app.page.locator("#prep-job")).to_be_hidden()
    expect(app.pack).to_be_visible()


def test_the_pack_has_its_own_address_title_and_section_list(app: FirmFinds):
    build_discord_pack(app)

    expect(app.page).to_have_url(re.compile(r"127\.0\.0\.1:\d+/$"))
    expect(app.page).to_have_title(f"{ROLE} at Discord · FirmFinds")
    outline = app.page.get_by_role("navigation", name="In this prep sheet")
    expect(outline.get_by_role("button")).to_have_text(SECTIONS)
    outline.get_by_role("button", name="People to know").click()
    expect(app.pack.get_by_role("heading", name="People to know")).to_be_focused()


# ----- The PDF, backup notes, step times and source previews -----


def test_download_pdf_prints_the_sheet_under_its_company_and_role(app: FirmFinds):
    app.page.add_init_script("window.print = () => { window.printedAs = document.title; }")
    app.open()
    app.build_sheet("Acme Corp.")

    app.button("Download PDF").click()

    assert app.page.evaluate("window.printedAs") == "FirmFinds_Acme_Corp_Data_Analyst_Intern"


def test_the_printed_sheet_shows_the_postings_address_and_no_buttons(app: FirmFinds):
    """Regression: the PDF showed the Practice interview button and "Open the posting ·
    Copy link", with no address a reader on paper could use."""
    build_discord_pack(app)
    app.page.emulate_media(media="print")
    app.page.evaluate("document.body.classList.add('printing-brief')")

    expect(app.pack.get_by_role("button", name="Practice interview")).to_be_hidden()
    expect(app.pack.get_by_role("button", name="Copy link")).to_be_hidden()
    posting = app.pack.get_by_role("link", name="Open the posting")
    printed = posting.evaluate("(a) => getComputedStyle(a, '::after').content")
    assert DISCORD_LINK in printed
    # Regression: a citation right after a label ("Reported: … [3]") printed its address too.
    labelled = app.pack.locator("li > strong.tag + a.citation")
    expect(labelled.first).to_be_attached()
    shown = labelled.evaluate_all("(all) => all.map((a) => getComputedStyle(a, '::after').content)")
    assert set(shown) == {"none"}


def test_a_note_appears_when_a_backup_model_wrote_part_of_the_sheet(app: FirmFinds):
    class BackupLLM(FakeLLM):
        def backup_note(self, steps=None) -> str | None:
            # The brief's fact check fell back to a backup model; the sheet's steps didn't.
            if steps is None or steps("9 fact_check"):
                return "The main AI model was down, so we downgraded to a backup model: x."
            return None

    app.site.llm = BackupLLM()
    app.open()
    app.build_sheet()

    expect(app.pack.get_by_role("note")).to_contain_text("The main AI model was down")


def test_a_finished_run_keeps_a_time_beside_each_step(app: FirmFinds):
    app.open()
    app.build_sheet()

    app.panel.get_by_role("button", name="Show the steps").click()

    times = app.panel.locator(".progress .step-time")
    expect(times.first).to_be_visible()
    assert all(re.fullmatch(r"<1s|\d+s|\d+m \d+s", text) for text in times.all_inner_texts())
    expect(app.panel.locator(".status-meter")).to_be_hidden()
    expect(app.panel.locator(".status-title")).to_contain_text("steps in")


def test_a_cited_line_previews_its_source_on_hover(app: FirmFinds):
    """The sheet's sources fill the preview. Regression: a prep sheet's citations showed
    nothing on hover, since only a brief set the sources the preview reads."""
    app.open()
    app.build_sheet()
    app.wait_until_still()

    app.pack.locator("a.citation").first.hover()

    tip = app.page.get_by_role("tooltip")
    expect(tip).to_be_visible()
    expect(tip).to_contain_text("acme.example")
    expect(tip).to_contain_text("Click to open the source")


# ----- Where a sheet lands -----

# How far the sheet's top is below the fixed top bar, once the page stops scrolling.
SHEET_BELOW_BAR = """async () => {
  let last = null;
  for (;;) {
    await new Promise((done) => setTimeout(done, 100));
    if (window.scrollY === last) break;
    last = window.scrollY;
  }
  const bar = document.querySelector(".top-bar").getBoundingClientRect().bottom;
  return document.querySelector("#home-results > .result").getBoundingClientRect().top - bar;
}"""


def expect_sheet_at_top(app: FirmFinds) -> None:
    """The sheet's top just below the top bar, not hidden under it or far below it."""
    gap = app.page.evaluate(SHEET_BELOW_BAR)
    assert 0 <= gap <= 40, f"the sheet's top is {gap:.0f} px below the top bar"


def open_saved(app: FirmFinds, role: str, from_menu: bool = False) -> None:
    place = app.open_menu() if from_menu else app.prep_packs
    if from_menu:
        place.get_by_role("button", name="Your prep sheets").click()
    place.get_by_role("button", name=re.compile(f"^{re.escape(role)}")).first.click()
    expect(app.page.get_by_text("Saved prep sheet from")).to_be_visible()


@pytest.mark.parametrize("size", [{"width": 1280, "height": 800}, {"width": 390, "height": 844}])
def test_a_saved_sheet_opens_at_its_top_not_the_pages(app: FirmFinds, size):
    # Regression: opening a saved sheet jumped to the top of the page, not of the sheet.
    app.page.set_viewport_size(size)
    phone = size["width"] < 940  # the saved sheets are in the Menu
    app.open("/")
    app.build_sheet("Acme", "Data Analyst Intern")
    expect_sheet_at_top(app)  # a new sheet too
    app.build_sheet("Globex", "Product Intern")

    app.open("/")  # from the top of the page
    open_saved(app, "Data Analyst Intern", phone)
    expect_sheet_at_top(app)

    app.page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")  # mid-sheet
    open_saved(app, "Product Intern", phone)
    expect_sheet_at_top(app)
