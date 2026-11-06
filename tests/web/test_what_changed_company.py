"""'What changed since last time' compares a company with itself. The same name on another
website may be another company (Mercury the bank, Mercury the insurer), and showing its
leaders as joined or left would be simply false."""

from firmfinds.accounts.briefs import MemoryBriefs
from tests.web.test_app import OneAccount, events, make_client
from tests.web.test_saved_briefs import SIGNED_IN

OLD_BRIEF = "# Mercury\n\n## People to know\n\n- Pat Lee, Chief Executive Officer [1]\n"


def saved_mercury(website: str | None) -> MemoryBriefs:
    briefs = MemoryBriefs()
    brief = {"company": "Mercury", "markdown": OLD_BRIEF}
    if website:
        brief["research"] = {"version": 1, "website": website, "facts": []}
    briefs.save("user-1", "Mercury", brief)
    return briefs


def research_mercury(tmp_path, briefs: MemoryBriefs, website: str) -> dict:
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)
    params = {"company": "Mercury", "website": website}
    return dict(events(client.get("/api/research", params=params, headers=SIGNED_IN)))["brief"]


def test_the_same_name_on_another_website_is_not_compared(tmp_path):
    brief = research_mercury(
        tmp_path, saved_mercury("https://mercury.example"), "mercury-ins.example"
    )

    assert "changes" not in brief
    assert "Pat Lee" not in str(brief)


def test_the_same_website_is_compared(tmp_path):
    brief = research_mercury(tmp_path, saved_mercury("https://mercury.example"), "mercury.example")

    lines = [line for section in brief["changes"]["sections"] for line in section["lines"]]
    assert {"kind": "removed", "text": "Pat Lee, Chief Executive Officer"} in lines


def test_how_the_website_is_typed_does_not_stop_the_comparison(tmp_path):
    saved = saved_mercury("https://www.mercury.example/about")

    assert "changes" in research_mercury(tmp_path, saved, "MERCURY.example")


def test_an_old_brief_that_does_not_say_its_website_is_not_compared(tmp_path):
    # Saved before briefs kept their research record, so it can't be told apart.
    assert "changes" not in research_mercury(tmp_path, saved_mercury(None), "mercury.example")
