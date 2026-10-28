"""Briefs saved to an account, in memory (the database version runs the same rules in SQL)."""

from firmfinds.accounts.briefs import MAX_BRIEF_BYTES, MAX_SAVED, MemoryBriefs


def brief(company: str, text: str = "Sells software.") -> dict:
    return {"company": company, "markdown": text, "html": f"<p>{text}</p>", "sources": {}}


def test_researching_a_company_again_keeps_only_the_latest_brief():
    briefs = MemoryBriefs()
    briefs.save("pat", "Datadog", brief("Datadog", "old"))
    briefs.save("pat", "datadog", brief("datadog", "new"))

    [saved] = briefs.recent("pat")

    assert briefs.get("pat", saved.id)["markdown"] == "new"


def test_an_account_keeps_its_latest_briefs_up_to_the_limit():
    briefs = MemoryBriefs()
    for n in range(MAX_SAVED + 3):
        briefs.save("pat", f"Company {n}", brief(f"Company {n}"))

    recent = briefs.recent("pat")

    assert len(recent) == MAX_SAVED
    assert recent[0].company == f"Company {MAX_SAVED + 2}"  # newest first


def test_one_account_never_sees_or_deletes_another_accounts_briefs():
    briefs = MemoryBriefs()
    briefs.save("pat", "Datadog", brief("Datadog"))
    [theirs] = briefs.recent("pat")

    assert briefs.recent("someone-else") == []
    assert briefs.get("someone-else", theirs.id) is None
    assert briefs.delete("someone-else", theirs.id) is False
    assert briefs.delete_all("someone-else") == 0
    assert briefs.get("pat", theirs.id) is not None


def test_an_oversized_brief_is_not_saved():
    briefs = MemoryBriefs()
    briefs.save("pat", "Huge", brief("Huge", "x" * MAX_BRIEF_BYTES))

    assert briefs.recent("pat") == []
