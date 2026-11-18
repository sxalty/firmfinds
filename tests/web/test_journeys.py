"""Whole journeys through the real FastAPI app with offline fakes, the way a person goes
through them: each step's result is what the next step works from."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.accounts.prep_packs import MemoryPacks
from firmfinds.accounts.settings import MemorySettings
from firmfinds.accounts.usage import MemoryStore, Person, Usage
from tests.fakes import FakeSearch
from tests.web.test_app import build, events, make_client, read_posting

ME = {"Authorization": "Bearer me"}
OTHER = {"Authorization": "Bearer other"}


class TwoAccounts:
    def person(self, authorization):
        if authorization == "Bearer me":
            return Person(user_id="user-me", email="me@example.com")
        if authorization == "Bearer other":
            return Person(user_id="user-other", email="other@example.com")
        return None


def age_saved_brief(briefs: MemoryBriefs, days: float) -> None:
    """Pretend the saved brief was researched `days` ago."""
    then = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    for row in briefs.rows:
        row["brief"]["research"] |= {"researched_at": then, "full_research_at": then}
        row["saved_at"] = datetime.now(UTC) - timedelta(days=days)


def saved_days_ago(briefs: MemoryBriefs, days: float) -> None:
    for row in briefs.rows:
        row["saved_at"] = datetime.now(UTC) - timedelta(days=days)


def uses(usage: Usage, kind: str) -> int:
    return sum(row["kind"] == kind for row in usage.store.rows)


def sheet(client, headers=ME, **more) -> dict:
    """A prep sheet for a pasted posting at Acme, as `headers`' account."""
    received = dict(events(build(client, read_posting(client, headers), headers, **more)))
    assert "error" not in received, received.get("error")
    return received["pack"]


UPDATED = "updated from your research"


def test_build_reopen_update_and_reopen(tmp_path):
    briefs, packs = MemoryBriefs(), MemoryPacks()
    usage = Usage(MemoryStore(), lambda: None)
    search = FakeSearch()
    _, client = make_client(
        tmp_path,
        search=search,
        sign_in=TwoAccounts(),
        briefs=briefs,
        prep_packs=packs,
        usage=usage,
    )

    # A sheet: its company is researched, the brief kept for later, one use spent.
    first = sheet(client)
    assert "Jane Doe" in first["markdown"] and UPDATED not in first["markdown"]
    full_searches = len(search.queries)
    assert uses(usage, "research") == 1
    assert briefs.rows[0]["brief"]["research"]["facts"]

    # Reopen it: the same sheet, free.
    [listed] = client.get("/api/prep-packs", headers=ME).json()["packs"]
    reopened = client.get(f"/api/prep-packs/{listed['id']}", headers=ME).json()
    assert reopened["markdown"] == first["markdown"]
    assert uses(usage, "research") == 1

    # Three days later: the company is updated, with fewer searches, and the sheet says so.
    age_saved_brief(briefs, days=3)
    search.queries.clear()
    update = sheet(client)
    assert UPDATED in update["markdown"] and 0 < len(search.queries) < full_searches
    assert "Jane Doe" in update["markdown"]
    assert uses(usage, "research") == 2

    # Still one kept brief, now the update, which can be updated again.
    [row] = briefs.rows
    assert row["brief"]["research"]["facts"]


def test_a_brief_past_two_weeks_is_researched_in_full_again(tmp_path):
    briefs = MemoryBriefs()
    search = FakeSearch()
    _, client = make_client(tmp_path, search=search, sign_in=TwoAccounts(), briefs=briefs)
    sheet(client)
    age_saved_brief(briefs, days=15)
    search.queries.clear()

    again = sheet(client)

    # More than an update's 3 searches, though shared links spare it some of the first's.
    assert UPDATED not in again["markdown"] and len(search.queries) > 3


def test_asking_for_full_research_skips_the_update(tmp_path):
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs)
    sheet(client)
    age_saved_brief(briefs, days=3)

    again = sheet(client, full="true")

    assert UPDATED not in again["markdown"]


def good_record(**changes) -> dict:
    then = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    fact = {"section": "people", "claim": "Jane Doe is CEO.", "source_ids": [1], "kind": "fact"}
    return {
        "version": 1,
        "website": "https://acme.example",
        "researched_at": then,
        "full_research_at": then,
        "facts": [fact],
        "sources": [{"id": 1, "url": "https://acme.example/", "title": "Acme"}],
        "contacts": [],
        "channels": [],
    } | changes


DAMAGED_RECORDS = {
    "no dates": {"researched_at": None, "full_research_at": None},
    "a date that isn't one": {"researched_at": "yesterday"},
    "a date without a time zone": {"researched_at": "2026-11-01T10:00:00"},
    "a fact of another shape": {"facts": [{"bad": "shape"}]},
    "facts that aren't a list": {"facts": "none"},
    "a source without its address": {"sources": [{"id": 1}]},
    "a contact of another shape": {"contacts": [{"bad": "shape"}]},
    "a fact citing nothing readable": {"facts": [{"source_ids": "1"}]},
}


@pytest.mark.parametrize("damage", DAMAGED_RECORDS.values(), ids=DAMAGED_RECORDS.keys())
def test_a_damaged_saved_record_means_full_research_not_an_error(tmp_path, damage):
    briefs = MemoryBriefs()
    record = good_record(**damage)
    briefs.save("user-me", "Acme", {"company": "Acme", "markdown": "# Acme", "research": record})
    saved_days_ago(briefs, 3)  # not today's brief, which a sheet would reuse as it is
    _, app_client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs)
    client = TestClient(app_client.app, raise_server_exceptions=False)

    response = build(client, read_posting(client, ME), ME)

    assert response.status_code == 200
    received = dict(events(response))
    assert "error" not in received
    assert UPDATED not in received["pack"]["markdown"]
    assert "Jane Doe" in received["pack"]["markdown"]


def test_a_good_saved_record_is_updated(tmp_path):
    # The damaged records above differ from this one only in what they name.
    briefs = MemoryBriefs()
    briefs.save(
        "user-me", "Acme", {"company": "Acme", "markdown": "# Acme", "research": good_record()}
    )
    saved_days_ago(briefs, 3)
    _, client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs)

    assert UPDATED in sheet(client)["markdown"]


def test_deleting_an_account_removes_all_it_kept_and_nothing_of_anyone_elses(tmp_path):
    briefs, packs, preferences = MemoryBriefs(), MemoryPacks(), MemorySettings()
    _, client = make_client(
        tmp_path, sign_in=TwoAccounts(), briefs=briefs, prep_packs=packs, preferences=preferences
    )
    for account in (ME, OTHER):
        sheet(client, account)
        client.put("/api/account/settings", json={"theme": "dark"}, headers=account)

    deleted = client.post("/api/account/delete", json={"confirm": "delete my account"}, headers=ME)

    assert deleted.json() == {"deleted": True}
    assert preferences.deleted == ["user-me"]
    assert {row["user_id"] for row in briefs.rows} == {"user-other"}
    assert "user-me" not in preferences.rows and "user-other" in preferences.rows
    assert client.get("/api/prep-packs", headers=OTHER).json()["packs"]
    assert client.get("/api/prep-packs", headers=ME).json()["packs"] == []


def test_deleting_all_prep_sheets_also_deletes_the_research_kept_for_them(tmp_path):
    briefs, packs = MemoryBriefs(), MemoryPacks()
    _, client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs, prep_packs=packs)
    sheet(client, ME)
    sheet(client, OTHER)

    deleted = client.delete("/api/prep-packs", headers=ME)

    assert deleted.json() == {"deleted": 1}
    assert {row["user_id"] for row in briefs.rows} == {"user-other"}
    assert client.get("/api/prep-packs", headers=OTHER).json()["packs"]
