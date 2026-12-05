"""Practice interview in a real browser: the sheet's questions one at a
time, a practice score and feedback after each answer, one follow-up, a summary."""

import json
import math
import re
import threading

import pytest
from playwright.sync_api import expect

from firmfinds.prep.pack import PrepItem, PrepTalk
from firmfinds.prep.practice import AnswerReview
from tests.e2e.firmfinds_page import FirmFinds
from tests.fakes import FakeLLM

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


def fake_speech(transcript: str) -> str:
    """A stand-in for the browser's speech-to-text, which Firefox doesn't have: once started,
    it "hears" the transcript all at once and stops."""
    return f"""
window.SpeechRecognition = class {{
  start() {{
    setTimeout(() => {{
      this.onresult({{ results: [[{{ transcript: {json.dumps(transcript)} }}]] }});
      this.onend();
    }}, 50);
  }}
  stop() {{}}
}};
"""


def test_a_long_spoken_answer_is_kept_to_the_limit_and_still_reviewed(app: FirmFinds):
    # Regression: typing stops at 3,000 characters, but speech filled the box by
    # script past it; the server refused the answer and the page said FirmFinds "may be
    # waking up".
    app.page.add_init_script(
        fake_speech("At the campus club I measured weekly sign-ups for the board. " * 70)
    )
    dialog = open_practice(app)

    dialog.get_by_role("button", name="Speak").click()
    box = dialog.get_by_label("Your answer")
    expect(box).not_to_have_value("")
    assert len(box.input_value()) == 3000

    dialog.get_by_role("button", name="Submit answer").click()
    expect(dialog.locator(".practice-score")).to_contain_text("Practice score")


# How many questions "Questions they may ask you" lists on the open sheet.
LISTED_QUESTIONS = """() => {
  const heading = [...document.querySelectorAll("#prep-result h2")].find(
    (h2) => h2.textContent.trim() === "Questions they may ask you",
  );
  let node = heading.nextElementSibling;
  while (node && !["OL", "H2"].includes(node.tagName)) node = node.nextElementSibling;
  return node && node.tagName === "OL" ? node.children.length : 0;
}"""


THREE_QUESTIONS = PrepTalk(
    likely_questions=[
        PrepItem(text="Tell me about a time you explained data to someone."),
        PrepItem(text="How would you find out why a dashboard shows a sudden drop?"),
        PrepItem(text="Describe a time you had to learn a new tool quickly."),
    ]
)


@pytest.mark.parametrize("talk, these", [(None, "this question"), (THREE_QUESTIONS, "these 3")])
def test_the_practice_hint_counts_the_listed_questions_and_names_why_this_company(
    app: FirmFinds, talk, these
):
    # Regression: "4 questions" over a list of 3 read as one missing. The fourth was
    # "Why do you want to work at …?", which the practice asks first.
    if talk:
        app.site.llm.prep_talk = talk
    app.open()
    app.build_sheet()

    listed = app.page.evaluate(LISTED_QUESTIONS)
    asked = listed + 1  # "Why Acme?" first
    minutes = max(5, math.floor(asked * 2.5 / 5 + 0.5) * 5)  # 2½ a question, to the nearest 5
    words = these if listed == 1 else f"{these} questions"
    expect(app.pack.locator(".practice-start .hint")).to_have_text(
        f"“Why Acme?” and {words}, about {minutes} minutes"
    )
    app.pack.get_by_role("button", name="Practice interview").click()
    dialog = app.page.get_by_role("dialog", name="Practice interview")
    expect(dialog.locator(".practice-count")).to_have_text(f"Question 1 of {asked}")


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


class ReviewWaits(FakeLLM):
    """An AI whose review of a practice answer waits until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.go = threading.Event()

    def structured(self, schema, system, user, step):
        if schema is AnswerReview:
            self.go.wait(15)
        return super().structured(schema, system, user, step)


def test_a_review_that_comes_back_after_skip_stays_off_the_next_screen(app: FirmFinds):
    """Regression: Skip stays clickable while an answer is being
    reviewed, and the review that came back afterwards covered the next screen, which
    then read "Question 3 of 2"."""
    ai = app.site.llm = ReviewWaits()
    dialog = open_practice(app)  # the sheet's one question
    dialog.get_by_label("Your answer").fill(FULL)
    dialog.get_by_role("button", name="Submit answer").click()
    expect(dialog.get_by_role("button", name="Reviewing…")).to_be_visible()
    dialog.get_by_role("button", name="Skip").click()
    expect(dialog.locator(".practice-count")).to_have_text("Summary")

    with app.page.expect_response("**/api/practice"):
        ai.go.set()
    app.page.wait_for_timeout(500)  # time for the page to have shown the late review

    expect(dialog.locator(".practice-count")).to_have_text("Summary")
    expect(dialog).to_contain_text("No answers this time")
    expect(dialog.locator(".practice-score")).to_have_count(0)


def test_a_too_short_answer_is_asked_for_more_without_a_review(app: FirmFinds):
    dialog = open_practice(app)

    dialog.get_by_label("Your answer").fill("I did it.")
    dialog.get_by_role("button", name="Submit answer").click()

    expect(dialog.get_by_role("alert")).to_contain_text("Write a little more first")
    expect(dialog.locator(".practice-score")).to_have_count(0)


def test_a_lost_connection_says_to_check_it_instead_of_the_browsers_words(app: FirmFinds):
    """Regression: the browser's own "Failed to fetch" showed instead of the page's words."""
    dialog = open_practice(app)
    app.page.context.set_offline(True)

    dialog.get_by_label("Your answer").fill(FULL)
    dialog.get_by_role("button", name="Submit answer").click()

    expect(dialog.locator(".form-error")).to_have_text(
        "Couldn't reach FirmFinds. Check your connection, then try again."
    )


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


def test_an_answer_can_be_spoken_into_the_box(app: FirmFinds):
    app.page.add_init_script(fake_speech("I built a SQL dashboard for the club"))
    dialog = open_practice(app)

    dialog.get_by_role("button", name="Speak").click()

    expect(dialog.get_by_label("Your answer")).to_have_value("I built a SQL dashboard for the club")
    expect(dialog.get_by_role("button", name="Speak")).to_have_attribute("aria-pressed", "false")
    expect(dialog.locator(".length-guide")).to_contain_text("when spoken")  # spoken words count


def test_a_browser_without_speech_to_text_shows_no_speak_button(app: FirmFinds):
    dialog = open_practice(app)  # Firefox has no SpeechRecognition

    expect(dialog.get_by_label("Your answer")).to_be_visible()
    expect(dialog.get_by_role("button", name="Speak")).to_have_count(0)


def test_the_answer_box_looks_like_the_sites_other_boxes(app: FirmFinds):
    """The same font, padding and border as the sign-in boxes, not the browser's own."""
    dialog = open_practice(app)
    looks = """box => {
        const style = getComputedStyle(box);
        return [style.fontFamily, style.padding, style.borderTopWidth, style.borderRadius];
    }"""

    answer_box = dialog.get_by_label("Your answer").evaluate(looks)
    assert answer_box == app.page.locator("#sign-in-email").evaluate(looks)


def test_the_answer_shows_how_long_it_takes_to_say_as_it_is_typed(app: FirmFinds):
    """Manual check: a two-line answer is "a bit short", a long paste "too long"; most
    interview answers run 1 to 2 minutes."""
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
    """Regression: letters typed without spaces left the guide at "About 1 s"."""
    dialog = open_practice(app)
    guide = dialog.locator(".length-guide")
    box = dialog.get_by_label("Your answer")

    box.fill("a" * 600)  # about 100 words' worth of letters: 43 s

    expect(guide).to_contain_text("About 40 s when spoken")
    box.press_sequentially("b" * 60)  # 47 s
    expect(guide).to_contain_text("About 50 s when spoken")


def test_the_time_moves_in_10_second_steps_not_with_every_word(app: FirmFinds):
    """10-second steps, from research on speaking pace, false precision, and numbers that
    change with every key."""
    dialog = open_practice(app)
    guide = dialog.locator(".length-guide")
    box = dialog.get_by_label("Your answer")
    shown = set()

    for words in range(100, 112):  # 43 s to 48 s
        box.fill("word " * words)
        shown.add(guide.inner_text().split(" when")[0])

    assert shown <= {"About 40 s", "About 50 s"}
