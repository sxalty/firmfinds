"""When things go wrong: limits reached, outages, and a connection that drops."""

from playwright.sync_api import Route, expect

from tests.e2e.firmfinds_page import FirmFinds
from tests.e2e.test_prep import DISCORD_LINK, with_discord
from tests.fakes import posting_text


def test_a_guest_is_stopped_at_the_limit_and_told_to_sign_in(app: FirmFinds):
    app.open()
    for company in ("Acme", "Globex", "Initech"):
        app.build_sheet(company)
    expect(app.uses_line).to_contain_text("No uses left this hour")

    app.site.llm.website_options["Umbrella"] = [("Umbrella", "https://umbrella.example")]
    app.prep(posting_text("Umbrella"))

    expect(app.error.first).to_contain_text("Sign in")
    assert app.site.uses() == 3


def test_new_sheets_pause_with_a_note_when_the_monthly_searches_run_out(app: FirmFinds):
    app.site.credits_left = lambda: 0
    app.page.goto(app.site.url)

    expect(app.panel.get_by_role("status").first).to_contain_text("New prep sheets are paused")
    expect(app.button("Build prep sheet")).to_be_disabled()
    expect(app.button("Try an example: Figma Intern")).to_be_disabled()


def test_new_sheets_pause_with_a_note_while_the_ai_is_not_answering(app: FirmFinds):
    from firmfinds.ai.health import AIHealth

    app.site.server.ai_health = health = AIHealth()
    health.failed()
    health.failed()
    app.page.goto(app.site.url)

    expect(app.panel.get_by_role("status").first).to_contain_text("isn't answering")
    expect(app.button("Build prep sheet")).to_be_disabled()


def test_the_button_comes_back_when_the_ai_pause_ends_without_a_reload(app: FirmFinds):
    """Regression: the page never checked again, so after the pause the button stayed off
    and the note still said to try again in 10 minutes."""
    from firmfinds.ai.health import AIHealth

    app.site.server.ai_health = health = AIHealth()
    health.failed()
    health.failed()
    app.page.clock.install()
    app.page.goto(app.site.url)
    expect(app.button("Build prep sheet")).to_be_disabled()

    health.answered()
    app.page.clock.fast_forward("01:00")

    expect(app.button("Build prep sheet")).to_be_enabled()
    expect(app.panel.get_by_text("isn't answering")).to_be_hidden()


def ask_for_the_website(app: FirmFinds) -> None:
    """A posting whose company's website isn't found, so the page asks for it; the next
    press of the button starts the run itself."""
    with_discord(app).open()
    app.prep(DISCORD_LINK)
    expect(app.page.get_by_label("Employer's website")).to_be_visible()
    app.page.get_by_label("Employer's website").fill("discord.example")


def test_a_failure_on_the_server_reads_in_plain_words_and_can_be_retried(app: FirmFinds):
    ask_for_the_website(app)
    app.site.fail_with = RuntimeError("internal-detail-secret")

    app.button("Build prep sheet").click()

    error = app.error.first
    expect(error).to_be_visible()
    expect(error).not_to_contain_text("internal-detail-secret")
    expect(error).not_to_contain_text("Traceback")
    expect(app.button("Build prep sheet")).to_be_enabled()

    app.site.fail_with = None
    app.button("Build prep sheet").click()
    app.expect_pack()


def test_a_lost_connection_says_to_check_the_connection(app: FirmFinds):
    ask_for_the_website(app)
    app.page.context.set_offline(True)

    app.button("Build prep sheet").click()

    expect(app.error.first).to_contain_text("connection")
    expect(app.button("Build prep sheet")).to_be_enabled()


def test_a_run_cut_off_before_it_began_says_so_instead_of_hanging(app: FirmFinds):
    def cut_off(route: Route) -> None:
        route.fulfill(status=200, headers={"Content-Type": "text/event-stream"}, body="")

    app.page.route("**/api/prep?*", cut_off)
    ask_for_the_website(app)

    app.button("Build prep sheet").click()

    expect(app.page.get_by_role("heading", name="Couldn't finish")).to_be_visible()
    expect(app.error.first).to_contain_text("dropped as this began")
    expect(app.button("Build prep sheet")).to_be_enabled()


def test_a_run_cut_off_midway_still_brings_its_sheet(app: FirmFinds):
    """Regression: a dropped connection (a phone sleeping, a network change) lost the sheet
    though its use was spent, and the page said to try again, spending another."""

    def cut_off(route: Route) -> None:
        whole = route.fetch().text()  # the run goes on at the server
        first_event = whole.split("\n\n")[0] + "\n\n"  # its token, then the line drops
        route.fulfill(status=200, headers={"Content-Type": "text/event-stream"}, body=first_event)

    app.page.route("**/api/prep?*", cut_off)
    ask_for_the_website(app)

    app.button("Build prep sheet").click()

    app.expect_pack()
    expect(app.error).to_be_hidden()
    assert app.site.uses() == 1
