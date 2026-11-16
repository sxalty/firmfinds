"""Ask your briefs: answers only from the account's own saved briefs, with their sources."""

from playwright.sync_api import expect

from tests.e2e.firmfinds_page import FirmFinds, eventually
from tests.web.test_journeys import AnsweringLLM


def ask(app: FirmFinds, question: str) -> None:
    app.open_tab("Ask your briefs")
    app.page.get_by_label("Your question").fill(question)
    app.button("Ask").click()


def test_a_guest_is_asked_to_sign_in_first(app: FirmFinds):
    app.open()
    app.open_tab("Ask your briefs")

    expect(app.panel("Ask your briefs")).to_contain_text(
        "Asking needs briefs saved to your account."
    )
    expect(app.button("Ask")).to_be_disabled()

    app.panel("Ask your briefs").get_by_role("button", name="Sign in").click()
    expect(app.page.get_by_role("dialog", name="Sign in")).to_be_visible()


def test_a_question_is_answered_from_a_saved_brief_with_its_source(app: FirmFinds):
    app.site.llm = AnsweringLLM()
    app.open()
    app.sign_in()
    app.research()

    ask(app, "Who runs Acme?")

    panel = app.panel("Ask your briefs")
    expect(panel.get_by_role("listitem").first).to_contain_text("Acme's CEO is Jane Doe.")
    expect(panel.get_by_role("link", name="[1]", exact=True)).to_be_visible()

    app.button("Open your Acme brief").first.click()

    expect(app.tab("Research a company")).to_have_attribute("aria-selected", "true")
    expect(app.brief).to_contain_text("Jane Doe")
    assert app.site.uses("ask") == 1


def test_asking_shows_what_is_happening_until_the_answer_arrives(app: FirmFinds):
    app.site.llm = AnsweringLLM()
    app.open()
    app.sign_in()
    app.research()
    held = []
    app.page.route("**/api/ask*", lambda route: held.append(route))
    app.open_tab("Ask your briefs")

    ask(app, "Who runs Acme?")

    panel = app.page.locator("#panel-ask")
    waiting = panel.get_by_role("heading", name="Reading your briefs…")
    expect(waiting).to_be_visible()
    expect(app.tab("Ask your briefs").locator(".spinner")).to_be_visible()
    expect(app.tab("Ask your briefs")).to_contain_text("working")

    eventually(lambda: bool(held))
    held[0].continue_()

    expect(panel.get_by_role("listitem").first).to_contain_text("Acme's CEO is Jane Doe.")
    expect(waiting).to_be_hidden()


def test_a_question_the_briefs_cannot_answer_says_so(app: FirmFinds):
    class NothingFoundLLM(AnsweringLLM):
        def structured(self, schema, system, user, step):
            return super().structured(schema, system, user.replace("Jane Doe", "Someone"), step)

    app.site.llm = AnsweringLLM()
    app.open()
    app.sign_in()
    app.research()
    app.site.llm = NothingFoundLLM()

    ask(app, "Who is the CFO of Acme?")

    expect(app.page.get_by_text("Not found in your briefs.", exact=True)).to_be_visible()


def test_a_too_short_question_is_caught_at_the_form(app: FirmFinds):
    app.open()
    app.sign_in()

    ask(app, "?")

    expect(app.error_in("Ask your briefs")).to_have_text("Please type a question.")
    assert app.site.uses("ask") == 0


def test_the_example_only_fills_in_the_question(app: FirmFinds):
    app.open()
    app.sign_in()
    app.open_tab("Ask your briefs")
    asked = []
    app.page.on("request", lambda request: "/api/ask" in request.url and asked.append(request))

    app.button("Try: Which companies raised money in 2026?").click()

    expect(app.page.get_by_label("Your question")).to_have_value(
        "Which companies raised money in 2026?"
    )
    app.page.evaluate("() => new Promise(requestAnimationFrame)")  # let a request show up
    assert not asked


def test_a_kept_source_whose_address_is_not_https_is_shown_as_words_not_a_link(app: FirmFinds):
    """Sources come back from the account's saved briefs. The server only writes https
    addresses there, but the page checks them itself wherever kept data becomes a link,
    and these two links were the ones that didn't (security cycle, 2026-11-15)."""
    app.site.llm = AnsweringLLM()
    app.open()
    app.sign_in()
    app.research()
    for row in app.site.briefs.rows:
        for source in row["brief"]["sources"].values():
            source["url"] = "javascript:alert(document.domain)"

    ask(app, "Who runs Acme?")

    panel = app.panel("Ask your briefs")
    expect(panel.get_by_role("listitem").first).to_contain_text("Acme's CEO is Jane Doe.")
    expect(panel.get_by_role("listitem").first).to_contain_text("[1]")
    expect(panel.get_by_text("Acme · Open your Acme brief")).to_be_visible()
    expect(panel.locator(".result a")).to_have_count(0)
