"""When things go wrong: limits reached, outages, and a connection that drops."""

from playwright.sync_api import Route, expect

from tests.e2e.firmfinds_page import FirmFinds


def test_a_guest_is_stopped_at_the_limit_and_told_when_a_use_returns(app: FirmFinds):
    app.open()
    for company in ("Acme", "Globex", "Initech"):
        app.research(company, f"{company.lower()}.example")
    expect(app.uses_line).to_contain_text("No uses left this hour")

    app.submit_research("Umbrella", "umbrella.example")

    expect(app.error_in("Research a company").first).to_contain_text("Sign in")
    assert app.site.uses() == 3


def test_research_pauses_with_a_note_when_the_monthly_searches_run_out(app: FirmFinds):
    app.site.credits_left = lambda: 0
    app.page.goto(app.site.url)

    expect(app.panel("Research a company").get_by_role("status").first).to_contain_text(
        "New research is paused"
    )
    expect(app.button("Research")).to_be_disabled()
    expect(app.button("Try an example: Datadog")).to_be_disabled()

    app.panel("Research a company").get_by_role("button", name="Find jobs").click()
    expect(app.tab("Find jobs")).to_have_attribute("aria-selected", "true")


def test_a_failure_on_the_server_reads_in_plain_words_and_can_be_retried(app: FirmFinds):
    app.site.fail_with = RuntimeError("internal-detail-secret")
    app.open()

    app.submit_research("Acme")

    error = app.error_in("Research a company").first
    expect(error).to_be_visible()
    expect(error).not_to_contain_text("internal-detail-secret")
    expect(error).not_to_contain_text("Traceback")
    expect(app.button("Research")).to_be_enabled()

    app.site.fail_with = None
    app.button("Research").click()
    app.expect_brief_for("Acme")


def test_a_lost_connection_says_to_check_the_connection(app: FirmFinds):
    app.open()
    app.page.context.set_offline(True)

    app.submit_research("Acme")

    expect(app.error_in("Research a company").first).to_contain_text("connection")
    expect(app.button("Research")).to_be_enabled()


def test_a_run_cut_off_midway_says_so_instead_of_hanging(app: FirmFinds):
    def cut_off(route: Route) -> None:
        step = '{"stage": "Reading the website", "status": "running"}'
        route.fulfill(
            status=200,
            headers={"Content-Type": "text/event-stream"},
            body=f"event: step\ndata: {step}\n\n",
        )

    app.page.route("**/api/research*", cut_off)
    app.open()

    app.submit_research("Acme")

    expect(app.page.get_by_role("heading", name="Stopped")).to_be_visible()
    expect(app.error_in("Research a company").first).to_be_visible()
    expect(app.button("Research")).to_be_enabled()
