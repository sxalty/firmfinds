"""Shared helpers for the security attack suite.

Everything here is offline: Tavily and the AI are faked, no real keys are used, and the
only network is a localhost uvicorn server started exactly as Render starts it
(``--proxy-headers --forwarded-allow-ips "*"``), so the X-Forwarded-For handling under
test is the real one.
"""

import contextlib
import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import uvicorn

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Usage
from firmfinds.core.budget import Budget
from firmfinds.core.run_log import RunLog
from firmfinds.services import Services
from tests.fakes import FakeLLM, FakeSearch, posting_text, site_result


class SlowLLM(FakeLLM):
    """An AI whose every answer takes a moment, so overlapping requests really overlap."""

    def __init__(self, delay: float = 0.1, **kwargs) -> None:
        super().__init__(**kwargs)
        self.delay = delay

    def structured(self, schema, system, user, step):
        time.sleep(self.delay)
        return super().structured(schema, system, user, step)

    def run_agent(self, *args, **kwargs):
        time.sleep(self.delay)
        return super().run_agent(*args, **kwargs)


def services_factory(
    tmp_path: Path,
    search: FakeSearch | None = None,
    llm: FakeLLM | None = None,
    site: str = "confirmed",
) -> Callable[[str, Budget | None, RunLog], Services]:
    """A make_services that reuses one search/LLM instance across every run, so a test can
    count the paid searches or AI calls a whole attack caused."""
    shared_search = search or FakeSearch()
    shared_llm = llm or FakeLLM()

    def make_services(label: str, budget: Budget | None, log: RunLog) -> Services:
        log.runs_dir = tmp_path / "runs"
        return Services(
            search=shared_search,
            llm=shared_llm,
            budget=budget or Budget(),
            log=log,
            check_site=lambda url, name: site_result(url, site),
        )

    return make_services


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextlib.contextmanager
def live_server(app) -> Iterator[str]:
    """Serve `app` on localhost exactly as Render does, and yield its base URL."""
    port = _free_port()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        proxy_headers=True,  # exactly as on Render (render.yaml)
        forwarded_allow_ips="*",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        if not server.started:
            raise RuntimeError("uvicorn did not start")
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def fresh_usage() -> Usage:
    """In-memory usage with the real default limits and no Tavily credit check."""
    return Usage(MemoryStore(), lambda: None)


def get(base: str, path: str, headers: dict | None = None, **params) -> httpx.Response:
    with httpx.Client(timeout=60) as client:
        return client.get(f"{base}{path}", params=params, headers=headers or {})


def prep_params(base: str, headers: dict | None = None, company: str = "Acme") -> dict:
    """What /api/prep needs for a pasted posting at `company`, read on the live server first
    (one website lookup)."""
    with httpx.Client(timeout=60) as client:
        answer = client.post(
            f"{base}/api/prep/posting", json={"text": posting_text(company)}, headers=headers or {}
        )
    answer.raise_for_status()
    return {"posting": answer.json()["token"], "company": company, "website": "acme.example"}


def disabled_sign_in() -> SignIn:
    return SignIn(None)
