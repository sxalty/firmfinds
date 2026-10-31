"""What visitors' text can do to files, logs, and error messages (pentest, 2026-10-31)."""

import re
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.core.budget import Budget
from firmfinds.core.run_log import RunLog
from firmfinds.research.graph import InvalidInput, clean_company_name
from firmfinds.research.reports import BadReport, clean_report
from firmfinds.web.app import create_app
from tests.fakes import run_slot_freed
from tests.security.harness import SlowLLM, live_server, services_factory


@pytest.mark.parametrize(
    "label",
    [
        "../../../tmp/owned",
        "..\\..\\windows",
        "/etc/passwd",
        "Acme\n\x1b[31mERROR",
        "\x00",
        "x" * 500,
    ],
)
def test_a_run_log_always_lands_in_runs_with_a_plain_name(tmp_path, label):
    log = RunLog(label, runs_dir=tmp_path / "runs", echo=lambda _: None)

    path = log.save(Budget(), {"brief.md": "text"})

    assert path.parent == tmp_path / "runs"
    assert re.fullmatch(r"[0-9_-]+_[a-z0-9-]{1,40}\.json|[0-9_-]+_run\.json", path.name)
    assert sorted(p.parent for p in (tmp_path / "runs").iterdir()) == [tmp_path / "runs"] * 2


@pytest.mark.parametrize(
    "name",
    [
        "Acme\x1b[31m Corp",  # a terminal colour code
        "Acme\x00",  # Postgres can't store it, so saving the brief failed quietly
        "Acme\x07\x08",
        "Acme\u202egnp.exe",  # text that reads backwards on the dashboard
        "Acme\x9b31m",  # the one-byte form of the terminal code
    ],
)
def test_control_characters_in_a_company_name_are_refused(name):
    with pytest.raises(InvalidInput):
        clean_company_name(name)


def test_control_characters_in_a_report_are_refused():
    with pytest.raises(BadReport):
        clean_report("Acme", "Revenue\x1b[2J was $5", "wrong", "")


def test_ordinary_names_from_any_language_still_work():
    for name in ("Société Générale", "株式会社メルカリ", "Ben & Jerry's", "AT&T", "Yandex N.V."):
        assert clean_company_name(name) == name


SECRET = "sk-SENTINEL-in-an-error-0001"


def test_a_failing_run_tells_the_reader_nothing_about_the_server(tmp_path):
    def broken_services(label, budget, log):
        raise RuntimeError(f"connect failed for /home/app/.env key={SECRET}")

    app = create_app(
        broken_services, usage=Usage(MemoryStore(), lambda: None), sign_in=SignIn(None), salt="s"
    )
    client = TestClient(app, raise_server_exceptions=False)

    run = client.get("/api/research", params={"company": "Acme", "website": "acme.example"})
    lookup = client.get("/api/website", params={"company": "Acme"})

    for response in (run, lookup):
        assert SECRET not in response.text and ".env" not in response.text
        assert "Traceback" not in response.text and "RuntimeError" not in response.text


def test_an_unexpected_crash_is_a_plain_500(tmp_path):
    class BrokenSignIn(SignIn):
        def person(self, authorization):
            raise RuntimeError(f"secret {SECRET} at /home/app/firmfinds/accounts/sign_in.py")

    app = create_app(
        services_factory(tmp_path),
        usage=Usage(MemoryStore(), lambda: None),
        sign_in=BrokenSignIn(None),
        salt="s",
    )

    response = TestClient(app, raise_server_exceptions=False).get("/api/limits")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"


def test_a_reader_who_leaves_mid_run_gives_the_run_slot_back(tmp_path):
    """Closing the tab during a brief must not keep the slot (and the one-run-per-person
    lock) taken: the run finishes in the background and gives both back."""
    app = create_app(
        services_factory(tmp_path, llm=SlowLLM(delay=0.05)),
        usage=Usage(MemoryStore(), lambda: None),
        sign_in=SignIn(None),
        salt="s",
    )
    with live_server(app) as base:
        with (
            httpx.Client(timeout=30) as client,
            client.stream(
                "GET", f"{base}/api/research", params={"company": "Acme", "website": "acme.example"}
            ) as stream,
        ):
            next(stream.iter_lines())  # the first progress step, then hang up

        assert app.state.runs.busy()  # still running for a moment
        deadline = time.monotonic() + 20
        while app.state.runs.busy() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert run_slot_freed(app)
        again = httpx.get(
            f"{base}/api/discover",
            params={"industry": "software", "location": "Chicago"},
            timeout=30,
        )
        assert again.status_code == 200 and "event: companies" in again.text
    assert threading.active_count() < 50
