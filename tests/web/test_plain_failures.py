"""When a service fails, every route answers in plain words: never a blank page or a raw
error. Each failure here is forced on purpose, through the real routes."""

import json

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.settings import MemorySettings
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.core.budget import BudgetExceeded
from firmfinds.core.models import Brief
from firmfinds.prep.posting import PostingFields
from tests.fakes import FakeLLM, FakeSearch, run_slot_freed
from tests.web.test_app import OneAccount, events, make_client, research

SIGNED_IN = {"Authorization": "Bearer good-token"}

RAW_WORDS = ("Traceback", "Internal Server Error", "Error:", "psycopg", "database down", "secret")


class DatabaseDown:
    """Any call on this store fails the way a paused database does."""

    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise ConnectionError("database down: secret connection details")

        return fail


def client_with(**stores) -> TestClient:
    _, client = make_client(sign_in=OneAccount(), **stores)
    return TestClient(client.app, raise_server_exceptions=False)


def assert_plain(response, status: int = 503) -> None:
    assert response.status_code == status
    assert response.headers["content-type"] == "application/json"
    message = response.json()["error"]
    assert len(message) > 20
    for word in RAW_WORDS:
        assert word not in message


ROUTES_NEEDING_THE_DATABASE = {
    "list prep sheets": ("prep_packs", "GET", "/api/prep-packs", None),
    "open a prep sheet": ("prep_packs", "GET", "/api/prep-packs/1", None),
    "delete a prep sheet": ("prep_packs", "DELETE", "/api/prep-packs/1", None),
    "delete all prep sheets": ("prep_packs", "DELETE", "/api/prep-packs", None),
    "delete all prep sheets, briefs": ("briefs", "DELETE", "/api/prep-packs", None),
    "delete account, briefs": (
        "briefs",
        "POST",
        "/api/account/delete",
        {"confirm": "delete my account"},
    ),
    "read settings": ("preferences", "GET", "/api/account/settings", None),
    "save settings": ("preferences", "PUT", "/api/account/settings", {"theme": "dark"}),
    "delete account, settings": (
        "preferences",
        "POST",
        "/api/account/delete",
        {"confirm": "delete my account"},
    ),
}


@pytest.mark.parametrize(
    "store, method, path, body",
    ROUTES_NEEDING_THE_DATABASE.values(),
    ids=ROUTES_NEEDING_THE_DATABASE.keys(),
)
def test_a_database_failure_is_a_plain_message(store, method, path, body):
    client = client_with(**{store: DatabaseDown()})

    assert_plain(client.request(method, path, json=body, headers=SIGNED_IN))


def test_the_dashboard_says_so_when_its_data_cannot_be_read():
    _, app_client = make_client(
        sign_in=OneAccount(), admin_user_ids={"user-1"}, run_stats=DatabaseDown()
    )
    client = TestClient(app_client.app, raise_server_exceptions=False)

    assert_plain(client.get("/api/dashboard", headers=SIGNED_IN))


def test_a_failed_account_deletion_can_be_tried_again():
    class FailsOnce(MemorySettings):
        failed = False

        def delete_account(self, user_id):
            if not self.failed:
                self.failed = True
                raise ConnectionError("database down")
            super().delete_account(user_id)

    preferences = FailsOnce()
    client = client_with(preferences=preferences)
    confirm = {"confirm": "delete my account"}

    assert_plain(client.post("/api/account/delete", json=confirm, headers=SIGNED_IN))
    again = client.post("/api/account/delete", json=confirm, headers=SIGNED_IN)

    assert again.json() == {"deleted": True}
    assert preferences.deleted == ["user-1"]


# ----- A sheet's own services -----


class BrokenSearch(FakeSearch):
    """Every Tavily call times out."""

    def search(self, query, step):
        raise TimeoutError("The read operation timed out")

    def extract(self, urls, step, **options):
        raise TimeoutError("The read operation timed out")


class BrokenLLM(FakeLLM):
    """Every AI call fails the way an overloaded service does, once the posting is read."""

    def structured(self, schema, system, user, step):
        if schema is PostingFields:
            return super().structured(schema, system, user, step)
        raise RuntimeError("503 UNAVAILABLE: high demand")

    def run_agent(self, *args, **kwargs):
        raise RuntimeError("503 UNAVAILABLE: high demand")


class GarbageLLM(FakeLLM):
    """Every AI answer is unreadable, once the posting is read."""

    def structured(self, schema, system, user, step):
        if schema is PostingFields:
            return super().structured(schema, system, user, step)
        raise ValueError("The AI returned an unreadable answer: 10 errors")


class OutOfCoins(FakeLLM):
    """Lumen answers every call with its out-of-coins error, once the posting is read."""

    def structured(self, schema, system, user, step):
        if schema is PostingFields:
            return super().structured(schema, system, user, step)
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
        {"search": BrokenSearch()},
        {"llm": BrokenLLM()},
        {"llm": GarbageLLM()},
        {"llm": OutOfCoins()},
        {"llm": OutOfCoinsAtTheWriter()},
        {"llm": TimeLimitAtTheWriter()},
        {"search": TavilyOutOfCredits()},
    ],
    ids=[
        "every search times out",
        "the AI is overloaded",
        "the AI answers garbage",
        "Lumen out of coins",
        "out of coins at the writer",
        "time limit",
        "Tavily out of credits",
    ],
)
def test_a_sheet_that_cannot_finish_says_so_without_leaking_details(broken):
    app, client = make_client(**broken)

    received = events(research(client))
    kinds = [kind for kind, _ in received]

    assert kinds[-1] == "done" and "pack" not in kinds
    [message] = [data["message"] for kind, data in received if kind == "error"]
    assert len(message) > 20
    for leak in ("secret", "429", "432", "Traceback", "TimeoutError", "RuntimeError", "ValueError"):
        assert leak not in json.dumps(received)
    assert run_slot_freed(app)  # never a held lock


class CheckerOutOfCoins(FakeLLM):
    def structured(self, schema, system, user, step):
        if schema.__name__ == "ClaimChecks":
            raise RuntimeError("429 insufficient_quota for key sk-secret")
        return super().structured(schema, system, user, step)


def test_a_sheet_the_fact_checker_could_not_check_says_why_in_plain_words():
    _, client = make_client(llm=CheckerOutOfCoins())

    pack = dict(events(research(client)))["pack"]

    assert "the AI's coins for this account ran out" in pack["markdown"]
    assert "sk-secret" not in json.dumps(pack)


def test_the_kept_briefs_being_down_still_gives_the_sheet_for_its_one_use():
    usage = Usage(MemoryStore(), lambda: None)
    client = client_with(usage=usage, briefs=DatabaseDown())

    received = dict(events(research(client, headers=SIGNED_IN)))

    assert "pack" in received and "error" not in received
    assert sum(row["kind"] == "research" for row in usage.store.rows) == 1
