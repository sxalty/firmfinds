"""What the page's scripts keep a copy of, the same as the server's. A script
can't import from Python, so each keeps its own copy with a note to keep the two alike, and
nothing checked that they were. A difference shows here instead of on the page: a class the
server writes that the page's cleaner drops, a progress line with no hover text, or a
setting the server refuses."""

import re

from firmfinds import messages
from firmfinds.accounts.settings import CHOICES, DEFAULTS
from firmfinds.ai.language_model import BACKUP_NOTE_START
from firmfinds.core.steps import STEPS
from firmfinds.prep.practice import MAX_ANSWER_CHARS, MIN_ANSWER_WORDS
from firmfinds.web.pages import STATIC_DIR
from firmfinds.web.sheet_html import SAFE_CLASSES, SAFE_TAGS


def script(name: str) -> str:
    return (STATIC_DIR / name).read_text()


def object_body(text: str, name: str) -> str:
    """The inside of `const NAME = {…};` (or `[…];`), up to its closing line."""
    found = re.search(rf"const {name} = [{{\[](.*?)\n[}}\]];", text, re.DOTALL)
    assert found, f"no {name} in the script"
    return found[1]


def number(text: str, name: str) -> int:
    found = re.search(rf"const {name} = (\d+);", text)
    assert found, f"no {name} in the script"
    return int(found[1])


def test_the_page_cleans_a_brief_as_the_server_writes_it():
    """sheet.js cleans every brief again before showing it (BRIEF_TAGS, BRIEF_CLASSES), as
    web/sheet_html.py does when it writes one (SAFE_TAGS, SAFE_CLASSES)."""
    sheet = script("sheet.js")
    tags = {
        tag.lower(): set(re.findall(r'"([\w-]+)"', attributes))
        for tag, attributes in re.findall(r"(\w+): \[([^\]]*)\]", object_body(sheet, "BRIEF_TAGS"))
    }
    bare = re.search(r'for \(const tag of "([A-Z0-9 ]+)"\.split\(" "\)\)\s+BRIEF_TAGS', sheet)
    assert bare
    tags |= {tag.lower(): set() for tag in bare[1].split()}
    classes = re.search(r"const BRIEF_CLASSES = new Set\((.*?)\.split", sheet, re.DOTALL)
    assert classes

    assert tags == {tag: set(attributes) for tag, attributes in SAFE_TAGS.items()}
    assert set("".join(re.findall(r'"([^"]*)"', classes[1])).split()) == SAFE_CLASSES


def test_settings_offer_what_the_server_keeps():
    """settings.js offers each setting's choices, and display-settings.js applies them before
    the page is drawn; accounts/settings.py refuses any other value."""
    settings = script("settings.js")
    page_defaults = dict(re.findall(r'(\w+): "(\w+)"', object_body(settings, "SETTING_DEFAULTS")))
    offered = {}
    for row in re.split(r'\n\s*name: "', object_body(settings, "SETTING_SECTIONS"))[1:]:
        name = row.split('"', 1)[0]
        switch = dict(re.findall(r'\b(on|off): "(\w+)"', row))
        options = re.findall(r'\["(\w+)", "', row)
        offered[name] = set(options) or {switch["on"], switch.get("off", page_defaults[name])}
    display = script("display-settings.js")
    applied = dict(
        re.findall(r'(\w+): \["[\w-]+", "(\w+)"\]', object_body(display, "DISPLAY_SETTINGS"))
    )

    assert page_defaults == DEFAULTS
    assert offered == {name: set(choices) for name, choices in CHOICES.items()}
    assert applied == {name: DEFAULTS[name] for name in applied} and applied


def test_every_progress_line_has_its_hover_text():
    """hover.js explains each progress line the server sends (core/steps.py)."""
    tips = re.findall(
        r'^ {2}(?:"([^"]+)"|(\w+)):', object_body(script("hover.js"), "STAGE_TIPS"), re.M
    )

    assert {quoted or bare for quoted, bare in tips} == {step.stage for step in STEPS if step.stage}


def test_the_backup_model_note_is_found_by_its_first_words():
    """sheet.js puts the note up top when a reliability note starts with these words."""
    found = re.search(r'const BACKUP_NOTE = "([^"]+)";', script("sheet.js"))

    assert found and BACKUP_NOTE_START.startswith(found[1])


def test_a_practice_answer_has_the_servers_limits():
    """practice.js stops typing at the server's length limit and asks for more words before
    sending, as prep/practice.py would otherwise refuse the answer."""
    practice = script("practice.js")

    assert number(practice, "MAX_ANSWER_CHARS") == MAX_ANSWER_CHARS
    assert number(practice, "MIN_PRACTICE_WORDS") == MIN_ANSWER_WORDS


# The page's message (app.js) and the server's (messages.py) for the same moment.
SAME_MESSAGE = {
    "STILL_RUNNING": "BUSY",
    "NOTHING_GIVEN": "NOTHING_GIVEN",
    "PACK_NOT_FOUND": "PACK_NOT_FOUND",
    "CLAIM_FAILED": "CLAIM_GONE",
    "ANSWER_TOO_SHORT": "ANSWER_TOO_SHORT",
    "SEARCHING_PAUSED": "SEARCHING_PAUSED",
    "AI_PAUSED": "AI_PAUSED",
    "RUN_GONE": "RUN_GONE",
}


def test_the_page_and_the_server_word_each_message_alike():
    """A visitor can get either side's message for the same moment, sometimes both at once
    (a refused sheet under the box, the page's own notice above it)."""
    app = script("app.js")
    page = {}
    for name in SAME_MESSAGE:
        found = re.search(rf'const {name} =\s*"([^"]+)";', app)
        assert found, f"no {name} in app.js"
        page[name] = found[1]
    typed = re.search(r"const typeToConfirm = \(phrase\) => `([^`]+)`;", app)
    assert typed

    assert page == {name: getattr(messages, server) for name, server in SAME_MESSAGE.items()}
    assert typed[1].replace("${phrase}", "{phrase}") == messages.TYPE_TO_DELETE
