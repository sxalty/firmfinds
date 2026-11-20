"""Practice interview in a real browser (2026-11-19): the sheet's questions one at a
time, a practice score and feedback after each answer, one follow-up, a summary."""

import re

from playwright.sync_api import expect

from firmfinds.prep.pack import PrepTalk
from tests.e2e.firmfinds_page import FirmFinds

VAGUE = "I like dashboards and I think they are useful for many teams and people."
FULL = (
    "At the campus club last spring, sign-ups were dropping. "
    "I built a SQL dashboard of weekly sign-ups for the board. "
    "The board moved the event night, so sign-ups rose 20% in a month."
)


def open_practice(app: FirmFinds, skip_why: bool = True):
    """The practice screen; past "Why do you want to work at Acme?" unless `skip_why` is
    False, to the sheet's own questions."""
    app.open()
    app.build_sheet()
    app.pack.get_by_role("button", name="Practice interview").click()
    dialog = app.page.get_by_role("dialog", name="Practice interview")
    expect(dialog).to_be_visible()
    if skip_why:
        expect(dialog.locator(".practice-question")).to_have_text(
            "Why do you want to work at Acme?"
        )
        dialog.get_by_role("button", name="Skip").click()
    return dialog


def answer(dialog, text: str) -> int:
    dialog.get_by_label("Your answer").fill(text)
    dialog.get_by_role("button", name="Submit answer").click()
    score = dialog.locator(".practice-score")
    expect(score).to_contain_text("Practice score")
    return int(re.search(r"(\d) / 5", score.inner_text())[1])


def test_a_full_example_scores_higher_than_a_vague_answer_and_is_quoted(app: FirmFinds):
    """Manual check: a vague answer and a full example; the full one scores higher and the
    feedback quotes the person's own words."""
    dialog = open_practice(app)

    vague = answer(dialog, VAGUE)
    dialog.get_by_role("button", name="Try again").click()
    expect(dialog.get_by_label("Your answer")).to_have_value(VAGUE)  # the draft is kept
    full = answer(dialog, FULL)

    assert full > vague
    quotes = dialog.locator(".practice-quote")
    expect(quotes.filter(has_text="I built a SQL dashboard").first).to_be_visible()


def test_a_follow_up_is_asked_once_and_the_summary_ends_the_session(app: FirmFinds):
    dialog = open_practice(app)
    answer(dialog, FULL)

    expect(dialog).to_contain_text("Follow-up: How did you know it worked?")
    dialog.get_by_label("Answer the follow-up").fill(
        "I checked the sign-up numbers each week in the dashboard, so I knew it worked."
    )
    dialog.get_by_role("button", name="Answer follow-up").click()
    expect(dialog).to_contain_text("Your follow-up answer")
    expect(dialog.get_by_label("Answer the follow-up")).to_have_count(0)  # only one

    dialog.get_by_role("button", name="See summary").click()
    expect(dialog).to_contain_text("Average practice score: 5.0 / 5 over 1 answer")
    dialog.get_by_role("button", name="Back to my sheet").click()
    expect(dialog).to_be_hidden()


def test_a_too_short_answer_is_asked_for_more_without_a_review(app: FirmFinds):
    dialog = open_practice(app)

    dialog.get_by_label("Your answer").fill("I did it.")
    dialog.get_by_role("button", name="Submit answer").click()

    expect(dialog.get_by_role("alert")).to_contain_text("Write a little more first")
    expect(dialog.locator(".practice-score")).to_have_count(0)


def test_a_sheet_without_questions_they_may_ask_has_no_practice(app: FirmFinds):
    app.site.llm.prep_talk = PrepTalk()  # nothing written, so no questions to practice
    app.open()
    app.build_sheet()

    expect(app.pack.get_by_role("heading", name="Questions they may ask you")).to_be_visible()
    expect(app.pack.get_by_role("button", name="Practice interview")).to_have_count(0)


def test_why_this_company_comes_first_and_credits_a_fact_from_the_sheet(app: FirmFinds):
    """Manual check: a generic answer, then one with a fact from the sheet; the second scores
    higher and the feedback names a fact to use."""
    dialog = open_practice(app, skip_why=False)
    expect(dialog.locator(".practice-count")).to_have_text("Question 1 of 2")

    generic = answer(dialog, "Acme is a great company and I would love to grow my career there.")
    expect(dialog).to_contain_text("A fact you could use: Acme sells monitoring software.")
    dialog.get_by_role("button", name="Try again").click()
    specific = answer(
        dialog,
        "Acme sells monitoring software, which I use in my systems class. "
        "I want to learn how data analysts measure how teams use it.",
    )

    assert specific > generic


# A stand-in for the browser's speech-to-text, which Firefox doesn't have: "hears" one
# sentence when started.
FAKE_SPEECH = """
window.SpeechRecognition = class {
  start() {
    setTimeout(() => {
      this.onresult({ results: [[{ transcript: "I built a SQL dashboard for the club" }]] });
      this.onend();
    }, 50);
  }
  stop() {}
};
"""


def test_an_answer_can_be_spoken_into_the_box(app: FirmFinds):
    app.page.add_init_script(FAKE_SPEECH)
    dialog = open_practice(app)

    dialog.get_by_role("button", name="Speak").click()

    expect(dialog.get_by_label("Your answer")).to_have_value("I built a SQL dashboard for the club")
    expect(dialog.get_by_role("button", name="Speak")).to_have_attribute("aria-pressed", "false")


def test_a_browser_without_speech_to_text_shows_no_speak_button(app: FirmFinds):
    dialog = open_practice(app)  # Firefox has no SpeechRecognition

    expect(dialog.get_by_label("Your answer")).to_be_visible()
    expect(dialog.get_by_role("button", name="Speak")).to_have_count(0)


def test_the_answer_shows_how_long_it_takes_to_say_as_it_is_typed(app: FirmFinds):
    """Manual check: a two-line answer is "a bit short", a long paste "too long"; most
    interview answers run 1 to 2 minutes (2026-11-19)."""
    dialog = open_practice(app)
    guide = dialog.locator(".length-guide")
    box = dialog.get_by_label("Your answer")
    expect(guide).to_be_hidden()  # nothing typed yet

    box.fill(FULL)  # 33 words: 14 seconds, shown to the nearest 10
    expect(guide).to_contain_text("About 10 s when spoken")
    expect(guide).to_contain_text("a bit short")

    box.fill("word " * 200)  # 1 min 26 s
    expect(guide).to_contain_text("About 1 min 30 s when spoken · a good length")

    box.fill("word " * 500)  # 3 min 34 s
    expect(guide).to_contain_text("too long")
    expect(guide.get_by_role("status")).to_have_text("too long: most answers are 1 to 2 minutes")


def test_the_length_moves_with_every_key_even_without_spaces(app: FirmFinds):
    """The owner typed letters without spaces and the guide stayed at "About 1 s" (2026-11-19)."""
    dialog = open_practice(app)
    guide = dialog.locator(".length-guide")
    box = dialog.get_by_label("Your answer")

    box.fill("a" * 600)  # about 100 words' worth of letters: 43 s

    expect(guide).to_contain_text("About 40 s when spoken")
    box.press_sequentially("b" * 60)  # 47 s
    expect(guide).to_contain_text("About 50 s when spoken")


def test_the_time_moves_in_10_second_steps_not_with_every_word(app: FirmFinds):
    """The owner chose 10-second steps after research on speaking pace, false precision, and
    numbers that change with every key (2026-11-19)."""
    dialog = open_practice(app)
    guide = dialog.locator(".length-guide")
    box = dialog.get_by_label("Your answer")
    shown = set()

    for words in range(100, 112):  # 43 s to 48 s
        box.fill("word " * words)
        shown.add(guide.inner_text().split(" when")[0])

    assert shown <= {"About 40 s", "About 50 s"}


def test_spoken_words_update_the_length_too(app: FirmFinds):
    app.page.add_init_script(FAKE_SPEECH)
    dialog = open_practice(app)

    dialog.get_by_role("button", name="Speak").click()

    expect(dialog.locator(".length-guide")).to_contain_text("when spoken")
