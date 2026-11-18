"""Company briefs kept for an account, in memory (the database version runs the same rules
in SQL). A prep sheet for the same company soon after reuses or updates the latest one."""

from firmfinds.accounts.briefs import MAX_BRIEF_BYTES, MAX_SAVED, MemoryBriefs


def brief(company: str, text: str = "Sells software.") -> dict:
    return {"company": company, "markdown": text, "html": f"<p>{text}</p>", "sources": {}}


def kept_companies(briefs: MemoryBriefs, user_id: str) -> list[str]:
    return [row["company"] for row in briefs.rows if row["user_id"] == user_id]


def test_researching_a_company_again_keeps_only_the_latest_brief():
    briefs = MemoryBriefs()
    briefs.save("pat", "Datadog", brief("Datadog", "old"))
    briefs.save("pat", "datadog", brief("datadog", "new"))

    latest = briefs.latest("pat", "DATADOG")

    assert latest is not None and latest[0]["markdown"] == "new"
    assert kept_companies(briefs, "pat") == ["datadog"]


def test_an_account_keeps_its_latest_briefs_up_to_the_limit():
    briefs = MemoryBriefs()
    for n in range(MAX_SAVED + 3):
        briefs.save("pat", f"Company {n}", brief(f"Company {n}"))

    kept = kept_companies(briefs, "pat")

    assert len(kept) == MAX_SAVED
    assert "Company 0" not in kept and f"Company {MAX_SAVED + 2}" in kept  # oldest go first


def test_one_account_never_sees_or_deletes_another_accounts_briefs():
    briefs = MemoryBriefs()
    briefs.save("pat", "Datadog", brief("Datadog"))

    assert briefs.latest("someone-else", "Datadog") is None
    assert briefs.delete_all("someone-else") == 0
    assert briefs.latest("pat", "Datadog") is not None


def test_deleting_all_removes_every_brief_of_the_account():
    briefs = MemoryBriefs()
    briefs.save("pat", "Datadog", brief("Datadog"))
    briefs.save("pat", "Notion", brief("Notion"))
    briefs.save("someone-else", "Notion", brief("Notion"))

    assert briefs.delete_all("pat") == 2
    assert kept_companies(briefs, "pat") == []
    assert kept_companies(briefs, "someone-else") == ["Notion"]


def test_an_oversized_brief_is_not_saved():
    briefs = MemoryBriefs()
    briefs.save("pat", "Huge", brief("Huge", "x" * MAX_BRIEF_BYTES))

    assert briefs.latest("pat", "Huge") is None
