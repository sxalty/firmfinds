"""Whole journeys through the real FastAPI app with offline fakes, the way a person goes
through them: each step's result is what the next step works from."""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.accounts.saved_items import COMPANIES, JOBS, MemorySaved
from firmfinds.accounts.settings import MemorySettings
from firmfinds.accounts.usage import MemoryStore, Person, Usage
from firmfinds.ask.answer import Answer, AnswerSentence, SearchWords
from firmfinds.core.models import Candidate, ClaimCheck, ClaimChecks
from tests.fakes import FakeLLM, FakeSearch
from tests.web.test_app import events, make_client

ME = {"Authorization": "Bearer me"}
OTHER = {"Authorization": "Bearer other"}
ACME = {"company": "Acme", "website": "acme.example"}


class TwoAccounts:
    def person(self, authorization):
        if authorization == "Bearer me":
            return Person(user_id="user-me", email="me@example.com")
        if authorization == "Bearer other":
            return Person(user_id="user-other", email="other@example.com")
        return None


class AnsweringLLM(FakeLLM):
    """FakeLLM that also answers Ask your briefs from the passages it is sent."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.passages_seen: list[str] = []

    def structured(self, schema, system, user, step):
        if schema is SearchWords:
            return SearchWords(companies=[], words=["CEO"])
        if schema is Answer:
            self.passages_seen.append(user)
            ceo = re.search(r"Passage (\d+) \(([^,]+), [^)]*\): Jane Doe", user)
            if not ceo:
                return Answer(sentences=[])
            text = f"{ceo.group(2)}'s CEO is Jane Doe."
            return Answer(sentences=[AnswerSentence(text=text, passage_ids=[int(ceo.group(1))])])
        if schema is ClaimChecks and user.lstrip().startswith("Claim 0: Acme's CEO"):
            return ClaimChecks(
                checks=[ClaimCheck(claim_id=0, reason="States it.", verdict="supported")]
            )
        return super().structured(schema, system, user, step)


def age_saved_brief(briefs: MemoryBriefs, days: float) -> None:
    """Pretend the saved brief was researched `days` ago (the sample brief has no research)."""
    then = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    for row in briefs.rows:
        if "research" not in row["brief"]:
            continue
        row["brief"]["research"] |= {"researched_at": then, "full_research_at": then}
        row["saved_at"] = datetime.now(UTC) - timedelta(days=days)


def uses(usage: Usage, kind: str) -> int:
    return sum(row["kind"] == kind for row in usage.store.rows)


def test_research_reopen_update_reopen_and_ask(tmp_path):
    briefs = MemoryBriefs(given={"user-me"})  # had the sample already
    usage = Usage(MemoryStore(), lambda: None)
    search = FakeSearch()
    _, client = make_client(
        tmp_path,
        llm=AnsweringLLM(),
        search=search,
        sign_in=TwoAccounts(),
        briefs=briefs,
        usage=usage,
    )

    # Research: the brief arrives, is saved, and one use is spent.
    first = dict(events(client.get("/api/research", params=ACME, headers=ME)))["brief"]
    assert "Jane Doe" in first["markdown"] and "update" not in first
    full_searches = len(search.queries)
    assert uses(usage, "research") == 1

    # Reopen it: the same brief, free, without the research record.
    [listed] = client.get("/api/briefs", headers=ME).json()["briefs"]
    assert listed["company"] == "Acme"
    reopened = client.get(f"/api/briefs/{listed['id']}", headers=ME).json()
    assert reopened["markdown"] == first["markdown"] and "research" not in reopened
    assert uses(usage, "research") == 1

    # Three days later: an update, with fewer searches, and it says what wasn't checked.
    age_saved_brief(briefs, days=3)
    search.queries.clear()
    update = dict(events(client.get("/api/research", params=ACME, headers=ME)))["brief"]
    assert "update" in update and 0 < len(search.queries) < full_searches
    since = datetime.fromisoformat(update["update"]["since"])  # what the page's note shows
    assert timedelta(days=2.9) < datetime.now(UTC) - since < timedelta(days=3.1)
    assert "Jane Doe" in update["markdown"]
    assert "changes" in update  # compared with the brief it updates
    assert uses(usage, "research") == 2

    # Still one saved brief, now the update, which can be updated again.
    [listed] = client.get("/api/briefs", headers=ME).json()["briefs"]
    reopened = client.get(f"/api/briefs/{listed['id']}", headers=ME).json()
    assert reopened["markdown"] == update["markdown"]
    assert briefs.get("user-me", listed["id"])["research"]["facts"]

    # Ask: answered from that brief, with a link back to it, and counted as a question.
    answer = client.post("/api/ask", json={"question": "Who runs Acme?"}, headers=ME).json()
    assert answer["sentences"][0]["text"] == "Acme's CEO is Jane Doe."
    assert answer["sources"][0]["brief_id"] == listed["id"]
    assert uses(usage, "ask") == 1


def test_opening_a_saved_brief_does_not_lose_what_the_next_update_needs(tmp_path):
    # Regression: the route removed the research record from the stored brief itself.
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs)
    events(client.get("/api/research", params=ACME, headers=ME))
    [row] = briefs.rows

    client.get(f"/api/briefs/{row['id']}", headers=ME)

    assert briefs.rows[0]["brief"]["research"]["facts"]


def test_a_brief_past_two_weeks_is_researched_in_full_again(tmp_path):
    briefs = MemoryBriefs()
    search = FakeSearch()
    _, client = make_client(tmp_path, search=search, sign_in=TwoAccounts(), briefs=briefs)
    events(client.get("/api/research", params=ACME, headers=ME))
    age_saved_brief(briefs, days=15)
    search.queries.clear()

    brief = dict(events(client.get("/api/research", params=ACME, headers=ME)))["brief"]

    # More than an update's 3 searches, though shared links spare it some of the first's.
    assert "update" not in brief and len(search.queries) > 3


def test_asking_for_full_research_skips_the_update(tmp_path):
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs)
    events(client.get("/api/research", params=ACME, headers=ME))
    age_saved_brief(briefs, days=3)

    params = ACME | {"full": "true"}
    brief = dict(events(client.get("/api/research", params=params, headers=ME)))["brief"]

    assert "update" not in brief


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
    _, app_client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs)
    client = TestClient(app_client.app, raise_server_exceptions=False)

    response = client.get("/api/research", params=ACME, headers=ME)

    assert response.status_code == 200
    received = dict(events(response))
    assert "error" not in received
    assert "update" not in received["brief"] and "Jane Doe" in received["brief"]["markdown"]


def test_a_good_saved_record_is_updated(tmp_path):
    # The damaged records above differ from this one only in what they name.
    briefs = MemoryBriefs()
    briefs.save(
        "user-me", "Acme", {"company": "Acme", "markdown": "# Acme", "research": good_record()}
    )
    _, client = make_client(tmp_path, sign_in=TwoAccounts(), briefs=briefs)

    received = dict(events(client.get("/api/research", params=ACME, headers=ME)))

    assert "update" in received["brief"]


def test_find_companies_save_one_then_research_it(tmp_path):
    usage = Usage(MemoryStore(), lambda: None)
    llm = FakeLLM(
        discovery_candidates=[
            Candidate(name="Acme", source_ids=[1], website="https://acme.example")
        ],
    )
    _, client = make_client(tmp_path, llm=llm, sign_in=TwoAccounts(), usage=usage)

    # Find companies: the card names the company and the website to research.
    params = {"industry": "B2B SaaS", "location": "Chicago"}
    received = dict(events(client.get("/api/discover", params=params, headers=ME)))
    [card] = [c for c in received["companies"]["companies"] if c["name"] == "Acme"]
    assert uses(usage, "discover") == 1

    # Save it: it comes back as the same card, from any device.
    website = card["website"]
    saved = client.post(
        "/api/saved-companies",
        json={"name": card["name"], "website": website, "research_website": website, "card": card},
        headers=ME,
    )
    assert saved.status_code == 200
    [item] = client.get("/api/saved-companies", headers=ME).json()["items"]
    assert item["card"] == card

    # Research it from the saved card. Discover and research share one pool of uses.
    research = {"company": item["name"], "website": item["research_website"]}
    brief = dict(events(client.get("/api/research", params=research, headers=ME)))["brief"]
    assert brief["company"] == "Acme" and "Jane Doe" in brief["markdown"]
    assert client.get("/api/limits", headers=ME).json()["left"] == 4


def test_find_jobs_save_one_remove_it_and_spend_no_use(tmp_path):
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(tmp_path, sign_in=TwoAccounts(), usage=usage)

    [card] = client.get("/api/jobs", params={"field": "Data analyst"}, headers=ME).json()["jobs"]
    job = {
        "title": card["title"],
        "company": card["company"],
        "location": card["location"],
        "url": card["apply_url"],
        "card": card,
    }
    saved = client.post("/api/saved-jobs", json=job, headers=ME).json()
    [item] = client.get("/api/saved-jobs", headers=ME).json()["items"]

    assert item["id"] == saved["id"] and item["card"] == card
    assert client.get("/api/saved-jobs", headers=OTHER).json()["items"] == []
    assert client.delete(f"/api/saved-jobs/{item['id']}", headers=OTHER).json()["deleted"] == 0
    assert client.delete(f"/api/saved-jobs/{item['id']}", headers=ME).json()["deleted"] == 1
    assert client.get("/api/saved-jobs", headers=ME).json()["items"] == []
    assert client.get("/api/limits", headers=ME).json()["left"] == 6
    assert uses(usage, "jobs") == 1


def test_deleting_an_account_removes_all_it_kept_and_nothing_of_anyone_elses(tmp_path):
    briefs = MemoryBriefs()
    jobs, companies = MemorySaved(JOBS), MemorySaved(COMPANIES)
    preferences = MemorySettings()
    _, client = make_client(
        tmp_path,
        sign_in=TwoAccounts(),
        briefs=briefs,
        saved_jobs=jobs,
        saved_companies=companies,
        preferences=preferences,
    )
    for account in (ME, OTHER):
        client.get("/api/briefs", headers=account)  # as the page does, giving the sample
        events(client.get("/api/research", params=ACME, headers=account))
        job = {"title": "Analyst", "url": "https://jobs.example/1"}
        client.post("/api/saved-jobs", json=job, headers=account)
        client.post("/api/saved-companies", json={"name": "Acme"}, headers=account)
        client.put("/api/account/settings", json={"theme": "dark"}, headers=account)

    deleted = client.post("/api/account/delete", json={"confirm": "delete my account"}, headers=ME)

    assert deleted.json() == {"deleted": True}
    assert preferences.deleted == ["user-me"]
    for rows in (briefs.rows, jobs.rows, companies.rows):
        assert {row["user_id"] for row in rows} == {"user-other"}
    assert "user-me" not in preferences.rows and "user-other" in preferences.rows
    assert client.get("/api/briefs", headers=OTHER).json()["briefs"]
    assert client.get("/api/briefs", headers=ME).json()["briefs"] == []


def test_ask_never_sends_the_ai_another_accounts_brief(tmp_path):
    briefs = MemoryBriefs()
    llm = AnsweringLLM()
    _, client = make_client(tmp_path, llm=llm, sign_in=TwoAccounts(), briefs=briefs)
    other_company = {"company": "Initech", "website": "initech.example"}
    events(client.get("/api/research", params=ACME, headers=ME))
    events(client.get("/api/research", params=other_company, headers=OTHER))

    answer = client.post("/api/ask", json={"question": "Who is the CEO?"}, headers=ME)

    assert answer.status_code == 200
    assert llm.passages_seen and "Initech" not in json.dumps(llm.passages_seen)
    assert "Acme" in json.dumps(llm.passages_seen)


def test_questions_have_their_own_hourly_limit_and_each_one_counts(tmp_path):
    briefs = MemoryBriefs()
    usage = Usage(MemoryStore(), lambda: None)
    _, client = make_client(
        tmp_path, llm=AnsweringLLM(), sign_in=TwoAccounts(), briefs=briefs, usage=usage
    )
    events(client.get("/api/research", params=ACME, headers=ME))
    allowed = usage.pools["questions"].per_account

    answers = [
        client.post("/api/ask", json={"question": f"Who runs Acme {n}?"}, headers=ME)
        for n in range(allowed + 1)
    ]

    assert [a.status_code for a in answers] == [200] * allowed + [429]
    assert "questions" in answers[-1].json()["error"]
    assert uses(usage, "ask") == allowed
