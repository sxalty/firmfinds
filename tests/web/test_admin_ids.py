"""Who gets the Dashboard, read from ADMIN_USER_IDS as on the live site (other tests hand
the app its admins directly). A mistake here must never let in someone it doesn't list."""

import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web import app as web_app
from tests.web.test_app import OneAccount

SIGNED_IN = {"Authorization": "Bearer good-token"}  # OneAccount's "user-1"


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch):
    """So a real .env can't fill in the variable these tests remove."""
    monkeypatch.setattr(web_app, "load_dotenv", lambda: False)


def client_with_env_admins() -> TestClient:
    return TestClient(
        web_app.create_app(
            lambda label, budget, log: None,
            usage=Usage(MemoryStore(), lambda: None),
            sign_in=OneAccount(),
            salt="test-salt",
        )
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("user-1", {"user-1"}),
        ("user-1,user-2", {"user-1", "user-2"}),
        (" user-1 , user-2 ,, ", {"user-1", "user-2"}),
        ("", set()),
        (" , ", set()),
    ],
)
def test_the_admin_list_is_read_as_comma_separated_ids(monkeypatch, value, expected):
    monkeypatch.setenv("ADMIN_USER_IDS", value)

    assert web_app.admin_ids() == expected


def test_no_admin_setting_means_no_admins(monkeypatch):
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)

    assert web_app.admin_ids() == set()


def test_an_account_on_the_list_opens_the_dashboard(monkeypatch):
    monkeypatch.setenv("ADMIN_USER_IDS", "someone-else, user-1")
    client = client_with_env_admins()

    assert client.get("/api/limits", headers=SIGNED_IN).json()["admin"] is True
    assert client.get("/api/dashboard", headers=SIGNED_IN).status_code == 200


@pytest.mark.parametrize("value", ["someone-else", "user-10", ""])
def test_an_account_not_on_the_list_does_not(monkeypatch, value):
    monkeypatch.setenv("ADMIN_USER_IDS", value)
    client = client_with_env_admins()

    assert "admin" not in client.get("/api/limits", headers=SIGNED_IN).json()
    assert client.get("/api/dashboard", headers=SIGNED_IN).status_code == 404


def test_a_guest_never_opens_the_dashboard(monkeypatch):
    monkeypatch.setenv("ADMIN_USER_IDS", "user-1")

    assert client_with_env_admins().get("/api/dashboard").status_code == 404
