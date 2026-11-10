"""When a service fails, every route answers in plain words: never a blank page or a raw
error. Each failure here is forced on purpose, through the real routes."""

import json

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.briefs import MemoryBriefs
from firmfinds.accounts.settings import MemorySettings
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.core.budget import BudgetExceeded
from firmfinds.core.models import Brief
from tests.ask.test_answer import RAMP
from tests.fakes import FakeLLM, FakeSearch
from tests.web.test_app import OneAccount, events, make_client, research
from tests.web.test_saved_briefs import SIGNED_IN

RAW_WORDS = ("Traceback", "Internal Server Error", "Error:", "psycopg", "database down", "secret")


class DatabaseDown:
    """Any call on this store fails the way a paused database does."""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise ConnectionError("database down: secret connection details")

        return fail


def client_with(tmp_path, **stores) -> TestClient:
    _, client = make_client(tmp_path, sign_in=OneAccount(), **stores)
    return TestClient(client.app, raise_server_exceptions=False)


def assert_plain(response, status: int = 503) -> None:
    assert response.status_code == status
    assert response.headers["content-type"] == "application/json"
    message = response.json()["error"]
    assert len(message) > 20
    for word in RAW_WORDS:
        assert word not in message


JOB = {"title": "Analyst", "url": "https://jobs.example/1"}
COMPANY = {"name": "Acme"}
REPORT = {"company": "Acme", "line": "A line", "reason": "wrong"}

ROUTES_NEEDING_THE_DATABASE = {
    "list briefs": ("briefs", "GET", "/api/briefs", None),
    "open a brief": ("briefs", "GET", "/api/briefs/1", None),
    "delete a brief": ("briefs", "DELETE", "/api/briefs/1", None),
    "delete all briefs": ("briefs", "DELETE", "/api/briefs", None),
    "Ask reading briefs": ("briefs", "POST", "/api/ask", {"question": "Who runs Ramp?"}),
    "delete account, briefs": (
        "briefs",
        "POST",
        "/api/account/delete",
        {"confirm": "delete my account"},
    ),
    "list saved jobs": ("saved_jobs", "GET", "/api/saved-jobs", None),
    "save a job": ("saved_jobs", "POST", "/api/saved-jobs", JOB),
    "remove a saved job": ("saved_jobs", "DELETE", "/api/saved-jobs/1", None),
    "list saved companies": ("saved_companies", "GET", "/api/saved-companies", None),
    "save a company": ("saved_companies", "POST", "/api/saved-companies", COMPANY),
    "read settings": ("preferences", "GET", "/api/account/settings", None),
    "save settings": ("preferences", "PUT", "/api/account/settings", {"theme": "dark"}),
    "delete account, settings": (
        "preferences",
        "POST",
        "/api/account/delete",
        {"confirm": "delete my account"},
    ),
    "send a report": ("reports", "POST", "/api/report", REPORT),
}


@pytest.mark.parametrize(
    "store, method, path, body",
    ROUTES_NEEDING_THE_DATABASE.values(),
    ids=ROUTES_NEEDING_THE_DATABASE.keys(),
)
def test_a_database_failure_is_a_plain_message(tmp_path, store, method, path, body):
    client = client_with(tmp_path, **{store: DatabaseDown()})

    assert_plain(client.request(method, path, json=body, headers=SIGNED_IN))


@pytest.mark.parametrize("broken", ["reports", "run_stats"])
def test_the_dashboard_says_so_when_its_data_cannot_be_read(tmp_path, broken):
    _, app_client = make_client(
        tmp_path,
        sign_in=OneAccount(),
        admin_user_ids={"user-1"},
        **{broken: DatabaseDown()},
    )
    client = TestClient(app_client.app, raise_server_exceptions=False)

    assert_plain(client.get("/api/dashboard", headers=SIGNED_IN))


def test_a_failed_account_deletion_can_be_tried_again(tmp_path):
    class FailsOnce(MemorySettings):
        failed = False

        def delete_account(self, user_id):
            if not self.failed:
                self.failed = True
                raise ConnectionError("database down")
            super().delete_account(user_id)

    preferences = FailsOnce()
    client = client_with(tmp_path, preferences=preferences)
    confirm = {"confirm": "delete my account"}

    assert_plain(client.post("/api/account/delete", json=confirm, headers=SIGNED_IN))
    again = client.post("/api/account/delete", json=confirm, headers=SIGNED_IN)

    assert again.json() == {"deleted": True}
    assert preferences.deleted == ["user-1"]


class AIDownOnAsk(FakeLLM):
    def structured(self, schema, system, user, step):
        raise RuntimeError("503 UNAVAILABLE: raw details")


def test_the_ai_being_down_on_ask_is_a_plain_message_and_frees_the_question(tmp_path):
    briefs = MemoryBriefs()
    briefs.save("user-1", "Ramp", RAMP.brief)
    app, client = make_client(tmp_path, llm=AIDownOnAsk(), sign_in=OneAccount(), briefs=briefs)

    response = client.post("/api/ask", json={"question": "Who runs Ramp?"}, headers=SIGNED_IN)

    assert_plain(response)
    assert "raw details" not in response.text
    assert not app.state.asking.busy()


@pytest.mark.parametrize(
    "error",
    [ValueError("bad JSON from a job source"), KeyError("jobs"), RuntimeError("boom")],
    ids=["unreadable answer", "missing field", "anything else"],
)
def test_an_unexpected_job_search_failure_is_a_plain_message(tmp_path, error):
    def broken_jobs(criteria):
        raise error

    _, app_client = make_client(tmp_path, find_jobs=broken_jobs)
    client = TestClient(app_client.app, raise_server_exceptions=False)

    response = client.get("/api/jobs", params={"field": "Data analyst"})

    assert_plain(response)
    assert "boom" not in response.text and "bad JSON" not in response.text


def test_an_unexpected_failure_on_a_companys_own_site_is_a_plain_message(tmp_path):
    def nothing_on_boards(criteria):
        from firmfinds.jobs.finder import Found

        return Found([], "", "", found_company=False)

    def broken_site(criteria, look_up):
        raise RuntimeError("boom")

    _, app_client = make_client(tmp_path, find_jobs=nothing_on_boards, jobs_on_site=broken_site)
    client = TestClient(app_client.app, raise_server_exceptions=False)

    assert_plain(client.get("/api/jobs", params={"company": "Acme"}))


# ----- A brief's own services -----


class OutOfCoins(FakeLLM):
    """Lumen answers every call with its out-of-coins error."""

    def structured(self, schema, system, user, step):
        raise RuntimeError("429 insufficient_quota: budget exceeded for key sk-secret")

    def run_agent(self, *args, **kwargs):
        raise RuntimeError("429 insufficient_quota: budget exceeded for key sk-secret")


class OutOfCoinsAtTheWriter(FakeLLM):
    def structured(self, schema, system, user, step):
        if schema is Brief:
            raise RuntimeError("429 insufficient_quota: budget exceeded for key sk-secret")
        return super().structured(schema, system, user, step)


class TimeLimitAtTheWriter(FakeLLM):
    def structured(self, schema, system, user, step):
        if schema is Brief:
            raise BudgetExceeded("time limit reached")
        return super().structured(schema, system, user, step)


class TavilyOutOfCredits(FakeSearch):
    def search(self, query, step):
        raise RuntimeError("432 UsageLimitExceededError: plan limit tvly-secret")

    def extract(self, urls, step, **options):
        raise RuntimeError("432 UsageLimitExceededError: plan limit tvly-secret")


@pytest.mark.parametrize(
    "broken",
    [
        {"llm": OutOfCoins()},
        {"llm": OutOfCoinsAtTheWriter()},
        {"llm": TimeLimitAtTheWriter()},
        {"search": TavilyOutOfCredits()},
    ],
    ids=["Lumen out of coins", "out of coins at the writer", "time limit", "Tavily out of credits"],
)
def test_a_brief_that_cannot_finish_says_so_without_leaking_details(tmp_path, broken):
    _, client = make_client(tmp_path, **broken)

    received = events(research(client))
    kinds = [kind for kind, _ in received]

    assert kinds[-1] == "done" and "brief" not in kinds
    [message] = [data["message"] for kind, data in received if kind == "error"]
    assert len(message) > 20
    for leak in ("secret", "429", "432", "Traceback", "RuntimeError"):
        assert leak not in json.dumps(received)


class CheckerOutOfCoins(FakeLLM):
    def structured(self, schema, system, user, step):
        if schema.__name__ == "ClaimChecks":
            raise RuntimeError("429 insufficient_quota for key sk-secret")
        return super().structured(schema, system, user, step)


def test_a_brief_the_fact_checker_could_not_check_says_why_in_plain_words(tmp_path):
    _, client = make_client(tmp_path, llm=CheckerOutOfCoins())

    brief = dict(events(research(client)))["brief"]

    assert (
        "The fact check couldn't run: the AI's coins for this account ran out" in brief["markdown"]
    )
    assert "sk-secret" not in json.dumps(brief)


def test_no_store_failure_spends_a_use_on_nothing(tmp_path):
    usage = Usage(MemoryStore(), lambda: None)
    client = client_with(tmp_path, usage=usage, briefs=DatabaseDown())

    assert_plain(client.post("/api/ask", json={"question": "Who runs Ramp?"}, headers=SIGNED_IN))

    assert usage.store.rows == []
