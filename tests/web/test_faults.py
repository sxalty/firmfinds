"""Fault injection: unlikely failures, forced on purpose, must end in a plain message,
never a stuck page, a held lock, or a server error."""

import json

import pytest

from firmfinds.accounts.usage import MemoryStore, TavilyCreditsLeft, Usage
from tests.fakes import FakeLLM, FakeSearch
from tests.web.test_app import OneAccount, events, make_client, research


class BrokenSearch(FakeSearch):
    """Every Tavily call times out."""

    def search(self, query, step):
        raise TimeoutError("The read operation timed out")

    def extract(self, urls, step, **options):
        raise TimeoutError("The read operation timed out")


class BrokenLLM(FakeLLM):
    """Every AI call fails the way an overloaded service does."""

    def structured(self, schema, system, user, step):
        raise RuntimeError("503 UNAVAILABLE: high demand")

    def run_agent(self, *args, **kwargs):
        raise RuntimeError("503 UNAVAILABLE: high demand")


class GarbageLLM(FakeLLM):
    """Every AI answer is unreadable."""

    def structured(self, schema, system, user, step):
        raise ValueError("The AI returned an unreadable answer: 10 errors")


def assert_ends_cleanly(app, received):
    kinds = [kind for kind, _ in received]
    shown = json.dumps(received)
    assert kinds[-1] == "done"
    for raw in ("Traceback", "TimeoutError", "RuntimeError", "ValueError"):
        assert raw not in shown  # readers see plain words, not Python errors
    assert not app.state.run_lock.locked()


@pytest.mark.parametrize(
    "broken",
    [{"search": BrokenSearch()}, {"llm": BrokenLLM()}, {"llm": GarbageLLM()}],
    ids=["every search times out", "the AI is overloaded", "the AI answers garbage"],
)
def test_a_brief_whose_services_all_fail_ends_in_plain_words(tmp_path, broken):
    app, client = make_client(tmp_path, **broken)

    received = events(research(client))

    assert_ends_cleanly(app, received)
    assert any(kind in ("error", "brief") for kind, _ in received)


def test_the_database_vanishing_before_the_cost_is_saved_still_finishes_the_brief(tmp_path):
    class GoneAfterStart(MemoryStore):
        def record_credits(self, use_id, credits):
            raise ConnectionError("server closed the connection unexpectedly")

    app, client = make_client(tmp_path, usage=Usage(GoneAfterStart(), lambda: None))

    received = events(research(client))

    assert [kind for kind, _ in received][-2:] == ["brief", "done"]
    assert not app.state.run_lock.locked()


def test_a_second_click_while_a_brief_runs_is_told_to_wait_and_uses_nothing(tmp_path):
    store = MemoryStore()
    app, client = make_client(tmp_path, usage=Usage(store, lambda: None))
    app.state.run_lock.acquire()  # a brief is running

    response = research(client)

    assert response.status_code == 429
    assert "still running" in response.json()["error"]
    assert store.rows == []
    app.state.run_lock.release()


@pytest.mark.parametrize(
    ("company", "status"),
    [
        ("A" * 10_000, 400),  # far too long
        ("   ", 400),  # only spaces
        ("Café ☕ 株式会社 ​", 200),  # accents, emoji, Japanese, a zero-width space
        ("<script>alert(1)</script><img src=x onerror=alert(2)>", 200),  # HTML in a name
    ],
)
def test_unusual_company_names_are_refused_or_researched_never_crash(tmp_path, company, status):
    _, client = make_client(tmp_path)

    response = client.get("/api/research", params={"company": company, "website": "acme.example"})

    assert response.status_code == status
    if status == 200:
        # The page inserts only the brief's html, so HTML typed as a name must arrive
        # there as harmless text (the raw name is only used for copying and file names).
        brief = next(data for kind, data in events(response) if kind == "brief")
        assert "<script>" not in brief["html"] and "<img" not in brief["html"]


@pytest.mark.parametrize(
    "header",
    ["Bearer " + "x" * 100_000, "Bearer \x00\x01", "bearer good-token", "Bearer good-token extra"],
)
def test_odd_sign_in_headers_mean_a_guest_not_an_error(tmp_path, header):
    _, client = make_client(tmp_path, sign_in=OneAccount())

    limits = client.get("/api/limits", headers={"Authorization": header})

    assert limits.status_code == 200
    assert limits.json()["signed_in"] is False


def test_an_unreadable_tavily_counter_does_not_block_anyone(monkeypatch):
    def garbled(request, timeout):
        raise json.JSONDecodeError("Expecting value", "<html>", 0)

    monkeypatch.setattr("urllib.request.urlopen", garbled)

    assert TavilyCreditsLeft("tvly-test")() is None


def test_out_of_range_query_values_are_refused_in_plain_words(tmp_path):
    _, client = make_client(tmp_path)

    response = client.get(
        "/api/discover", params={"industry": "SaaS", "location": "Chicago", "size": "-5--1"}
    )

    assert response.status_code == 400
    assert "isn't a size" in response.json()["error"]
