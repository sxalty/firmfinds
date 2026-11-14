"""Briefs saved to an account, in memory (the database version runs the same rules in SQL)."""

from datetime import UTC, datetime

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


# The sample brief is given once, as an ordinary saved brief (2026-11-14).
WRITTEN = datetime(2026, 11, 14, 12, tzinfo=UTC)


def test_the_sample_is_given_once_and_stays_gone_once_deleted():
    briefs = MemoryBriefs()
    briefs.give_once("me", "AMD", {"markdown": "# AMD"}, WRITTEN)
    briefs.give_once("me", "AMD", {"markdown": "# AMD"}, WRITTEN)
    [sample] = briefs.recent("me")
    assert (sample.company, sample.saved_at) == ("AMD", WRITTEN)

    briefs.delete("me", sample.id)
    briefs.give_once("me", "AMD", {"markdown": "# AMD"}, WRITTEN)  # signing in again

    assert briefs.recent("me") == []
    briefs.give_once("someone else", "AMD", {"markdown": "# AMD"}, WRITTEN)
    assert [b.company for b in briefs.recent("someone else")] == ["AMD"]


def test_the_sample_never_replaces_the_accounts_own_brief_and_newer_ones_go_above_it():
    briefs = MemoryBriefs()
    briefs.save("me", "amd", {"markdown": "mine"})
    briefs.give_once("me", "AMD", {"markdown": "sample"}, WRITTEN)
    [own] = briefs.recent("me")
    assert briefs.get("me", own.id) == {"markdown": "mine"}

    other = MemoryBriefs()
    other.give_once("me", "AMD", {"markdown": "sample"}, WRITTEN)
    other.save("me", "Acme", {"markdown": "# Acme"})
    assert [b.company for b in other.recent("me")] == ["Acme", "AMD"]
