"""Briefs saved to the signed-in account: saved after research, listed, opened, deleted."""

from firmfinds.accounts.briefs import MemoryBriefs
from tests.web.test_app import OneAccount, events, make_client

SIGNED_IN = {"Authorization": "Bearer good-token"}
ACME = {"company": "Acme", "website": "acme.example"}


def test_a_signed_in_brief_is_saved_and_reopens_without_using_a_brief(tmp_path):
    briefs = MemoryBriefs(given={"user-1"})  # had the sample already
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)
    sent = dict(events(client.get("/api/research", params=ACME, headers=SIGNED_IN)))["brief"]
    left = client.get("/api/limits", headers=SIGNED_IN).json()["left"]

    [saved] = client.get("/api/briefs", headers=SIGNED_IN).json()["briefs"]
    reopened = client.get(f"/api/briefs/{saved['id']}", headers=SIGNED_IN).json()

    assert saved["company"] == "Acme"
    assert reopened["html"] == sent["html"] and reopened["markdown"] == sent["markdown"]
    assert client.get("/api/limits", headers=SIGNED_IN).json()["left"] == left


def test_a_guests_brief_is_not_saved_on_the_server(tmp_path):
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    events(client.get("/api/research", params=ACME))

    assert briefs.rows == []
    answer = client.get("/api/briefs")
    assert answer.status_code == 401 and "Sign in" in answer.json()["error"]


def test_deleting_one_brief_and_then_all_of_them(tmp_path):
    briefs = MemoryBriefs(given={"user-1"})  # had the sample already
    for company in ("Acme", "Beta", "Gamma"):
        briefs.save("user-1", company, {"company": company, "html": "", "markdown": ""})
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)
    acme = next(b for b in briefs.recent("user-1") if b.company == "Acme")

    assert client.delete(f"/api/briefs/{acme.id}", headers=SIGNED_IN).json() == {"deleted": 1}
    assert client.get(f"/api/briefs/{acme.id}", headers=SIGNED_IN).status_code == 404
    assert client.delete("/api/briefs", headers=SIGNED_IN).json() == {"deleted": 2}
    assert client.get("/api/briefs", headers=SIGNED_IN).json() == {"briefs": []}


def test_another_accounts_brief_cannot_be_opened_or_deleted(tmp_path):
    briefs = MemoryBriefs()
    briefs.save("someone-else", "Secret Co", {"company": "Secret Co", "html": "", "markdown": ""})
    [theirs] = briefs.recent("someone-else")
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    assert client.get(f"/api/briefs/{theirs.id}", headers=SIGNED_IN).status_code == 404
    assert client.delete(f"/api/briefs/{theirs.id}", headers=SIGNED_IN).json() == {"deleted": 0}
    assert briefs.recent("someone-else") != []


def test_an_account_gets_the_sample_brief_once_and_a_deleted_one_stays_gone(tmp_path):
    """The AMD brief is an ordinary past brief, given once (2026-11-14)."""
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    [sample] = client.get("/api/briefs", headers=SIGNED_IN).json()["briefs"]
    opened = client.get(f"/api/briefs/{sample['id']}", headers=SIGNED_IN).json()
    assert sample["company"] == "AMD" and sample["saved_at"].startswith("2026-11-14")
    assert sample["example"] is True  # listed as "AMD (Example)"
    assert opened["markdown"].startswith("# AMD") and "Financial transparency" in opened["html"]

    client.delete(f"/api/briefs/{sample['id']}", headers=SIGNED_IN)
    assert client.get("/api/briefs", headers=SIGNED_IN).json() == {"briefs": []}


def test_the_accounts_own_amd_brief_is_not_the_example(tmp_path):
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)
    client.get("/api/briefs", headers=SIGNED_IN)  # given the sample

    briefs.save("user-1", "AMD", {"company": "AMD", "html": "", "markdown": "# AMD"})
    [own] = client.get("/api/briefs", headers=SIGNED_IN).json()["briefs"]

    assert own["company"] == "AMD" and "example" not in own


class NoSampleBriefs(MemoryBriefs):
    def give_once(self, user_id, company, brief, saved_at):
        raise ConnectionError("table missing")


def test_failing_to_give_the_sample_never_hides_the_accounts_briefs(tmp_path):
    briefs = NoSampleBriefs()
    briefs.save("user-1", "Acme", {"company": "Acme", "html": "", "markdown": ""})
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    [mine] = client.get("/api/briefs", headers=SIGNED_IN).json()["briefs"]

    assert mine["company"] == "Acme"


class BrokenBriefs(MemoryBriefs):
    def save(self, user_id, company, brief):
        raise ConnectionError("database down")


def test_a_failed_save_never_stops_the_brief(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=BrokenBriefs())

    received = dict(events(client.get("/api/research", params=ACME, headers=SIGNED_IN)))

    assert "brief" in received and "error" not in received


def test_a_saved_brief_keeps_its_research_for_later_runs_but_not_for_the_page(tmp_path):
    # (2026-10-28): reuse past research to spend fewer Tavily credits and tokens.
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)
    events(client.get("/api/research", params=ACME, headers=SIGNED_IN))

    [stored] = briefs.rows
    record = stored["brief"]["research"]
    shown = client.get(f"/api/briefs/{stored['id']}", headers=SIGNED_IN).json()

    assert record["website"] == "https://acme.example" and record["researched_at"]
    assert record["facts"] and all(f["source_ids"] for f in record["facts"])
    assert any(e["text"] for f in record["facts"] for e in f["evidence"])  # quotes kept
    cited = {i for f in record["facts"] for i in f["source_ids"]}
    cited |= {i for c in record["contacts"] + record["channels"] for i in c["source_ids"]}
    assert {s["id"] for s in record["sources"]} <= cited  # only sources the brief cited
    assert all("content" not in s for s in record["sources"])  # no full pages
    assert "research" not in shown and shown["html"]


def test_a_second_brief_on_a_company_says_what_changed_since_the_first(tmp_path):
    briefs = MemoryBriefs()
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=briefs)

    first = dict(events(client.get("/api/research", params=ACME, headers=SIGNED_IN)))["brief"]
    [(_, saved_at)] = [briefs.latest("user-1", "Acme")]
    second = dict(events(client.get("/api/research", params=ACME, headers=SIGNED_IN)))["brief"]

    assert "changes" not in first  # nothing to compare with yet
    assert second["changes"]["since"] == saved_at.isoformat()
    assert second["changes"]["sections"] == []  # the same facts: no changes


def test_a_guest_brief_has_no_changes(tmp_path):
    _, client = make_client(tmp_path, sign_in=OneAccount(), briefs=MemoryBriefs())

    events(client.get("/api/research", params=ACME))
    again = dict(events(client.get("/api/research", params=ACME)))["brief"]

    assert "changes" not in again
