"""The load test's own rules: it can't reach a live service, and it counts fairly."""

import re

import pytest
from fastapi.testclient import TestClient

from evals.load_test import PAGE_FILES, POSTING, Results, percentile
from evals.load_test_server import only_this_computer
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.web.app import create_app
from tests.web.test_app import make_client


def test_only_this_computer_is_reachable():
    lookup = only_this_computer(lambda host, *args, **kwargs: f"found {host}")

    assert lookup("127.0.0.1", 80) == "found 127.0.0.1"
    assert lookup("/run/postgres.sock") == "found /run/postgres.sock"
    for live in ("firmfinds.com", b"api.tavily.com", "db.supabase.co"):
        with pytest.raises(OSError, match="doesn't reach"):
            lookup(live, 443)


def test_percentile_of_answers():
    assert percentile([], 0.5) is None
    assert percentile([3.0, 1.0, 2.0], 0.5) == 2.0
    assert percentile([1.0, 2.0], 1) == 2.0


def test_a_full_house_is_a_refusal_but_a_timeout_or_server_error_is_a_failure():
    results = Results()
    results.record("prep", 1, 429, "All slots are full")
    results.record("prep", 1, 200)
    results.record("quick", 1, -1, "ReadTimeout")
    results.record("page", 1, 500, "boom")

    assert results.failures() == 2
    assert results.refused("prep") == "1/2"
    assert results.total() == 4
    assert not any(problem.startswith("prep") for problem in results.unexpected)


def test_the_sample_posting_is_read_so_prep_sheets_get_built():
    _, client = make_client()

    answer = client.post("/api/prep/posting", json={"text": POSTING.format(company="Canva")})

    assert answer.status_code == 200, answer.text
    assert answer.json()["token"]


def test_a_visit_fetches_every_stylesheet_and_script_the_home_page_loads():
    app = create_app(
        lambda *_: None, usage=Usage(MemoryStore(), lambda: None), sign_in=SignIn(None), salt="t"
    )
    page = TestClient(app).get("/").text

    loaded = re.findall(r'(?:href|src)="(/static/[^"?]+\.(?:css|js))', page)
    assert loaded and sorted(PAGE_FILES) == sorted(set(loaded))
