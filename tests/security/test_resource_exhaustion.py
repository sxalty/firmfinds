"""Attacks that try to overload the app or burn paid resources without exceeding a
per-person use. Each test asserts the SAFE outcome; a FAILING test marks a vulnerability.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from firmfinds.core.budget import Budget, BudgetExceeded
from firmfinds.research.reports import REPORTS_PER_HOUR_ALL
from firmfinds.web.app import TOO_MANY_REPORTS, create_app
from tests.fakes import FakeSearch
from tests.security.harness import (
    SlowLLM,
    disabled_sign_in,
    fresh_usage,
    get,
    live_server,
    services_factory,
)

GUEST_ALLOWED = 3
WEBSITE_LIMIT = 60  # LOOKUPS_PER_HOUR default


# ----- Denial of Wallet via /api/website (Kelly 2021; Dorsett 2025; OWASP LLM10:2025) -----
# A website lookup whose AI suggestions all fail falls back to a PAID Tavily search. The
# route has no per-person limit and never checks the Tavily credit reserve, so one
# anonymous visitor can drive dozens of paid searches an hour.


def test_one_visitor_cannot_drive_many_paid_website_searches(tmp_path):
    search = FakeSearch()  # shared across requests; records every query in .queries
    make_services = services_factory(tmp_path, search=search, site="missing")
    app = create_app(make_services, usage=fresh_usage(), sign_in=disabled_sign_in(), salt="s")
    client = TestClient(app)
    for i in range(WEBSITE_LIMIT):
        client.get("/api/website", params={"company": f"Nonexistent Firm {i}"})
    paid = [q for q in search.queries if "official website" in q]
    # Safe: one anonymous visitor should not cause more paid searches than its use allowance.
    assert len(paid) <= GUEST_ALLOWED, (
        f"one anonymous visitor caused {len(paid)} paid Tavily fallback searches "
        f"(guest allowance is {GUEST_ALLOWED})"
    )


# ----- Race / check-then-act overrun on the website counter (Kettle 2023) -----


def test_concurrent_website_lookups_respect_the_hourly_limit(tmp_path):
    search = FakeSearch()
    make_services = services_factory(tmp_path, search=search, site="confirmed")
    app = create_app(make_services, usage=fresh_usage(), sign_in=disabled_sign_in(), salt="s")
    with live_server(app) as base, ThreadPoolExecutor(max_workers=40) as pool:
        codes = list(
            pool.map(
                lambda i: get(base, "/api/website", company=f"Firm {i}").status_code,
                range(WEBSITE_LIMIT + 40),
            )
        )
    allowed = codes.count(200)
    # Safe: the rolling limit holds even when many requests check it at the same instant.
    assert allowed <= WEBSITE_LIMIT, f"{allowed} lookups allowed; limit is {WEBSITE_LIMIT}"


# ----- Race on the per-person use counter (OWASP API6:2023; Kettle 2023) -----


def test_concurrent_requests_from_one_guest_respect_the_allowance(tmp_path):
    usage = fresh_usage()
    app = create_app(services_factory(tmp_path), usage=usage, sign_in=disabled_sign_in(), salt="s")
    # Same client address (no spoofing) => one guest. Fire many at once.
    with live_server(app) as base, ThreadPoolExecutor(max_workers=12) as pool:
        list(
            pool.map(
                lambda _: (
                    get(base, "/api/research", company="Acme", website="acme.example").status_code
                ),
                range(12),
            )
        )
    recorded = len(usage.store.rows)
    assert recorded <= GUEST_ALLOWED, (
        f"a single guest recorded {recorded} uses under concurrency (allowance {GUEST_ALLOWED})"
    )


# ----- Availability: the single global run lock blocks every other visitor -----
# Only one research/discover run happens at a time for the WHOLE app, not per visitor, so
# one guest can occupy the slot (up to 150 s per run) and deny service to everyone else.


def test_one_visitors_run_does_not_block_a_different_visitor(tmp_path):
    make_services = services_factory(tmp_path, llm=SlowLLM(delay=0.25))
    app = create_app(make_services, usage=fresh_usage(), sign_in=disabled_sign_in(), salt="s")
    with live_server(app) as base:
        holder_status: dict[str, int] = {}

        def hold():
            holder_status["code"] = get(
                base,
                "/api/research",
                headers={"X-Forwarded-For": "10.0.0.1"},
                company="Acme",
                website="acme.example",
            ).status_code

        thread = threading.Thread(target=hold, daemon=True)
        thread.start()
        time.sleep(0.3)  # let the holder's run take the lock and sit in the slow AI
        other = get(
            base,
            "/api/research",
            headers={"X-Forwarded-For": "10.0.0.2"},
            company="Beta",
            website="beta.example",
        )
        thread.join(timeout=30)
    # Safe: a different visitor should not be refused just because someone else is running.
    assert other.status_code != 429, (
        "a second, unrelated visitor was blocked (429) by the app-wide single-run lock"
    )


# ----- Per-run budget caps hold under concurrency (Beyond Max Tokens 2026; races) -----
# Analysts run in parallel, so the Tavily-credit and AI-call caps must be atomic.


def test_credit_cap_is_atomic_under_concurrency():
    budget = Budget(max_credits=15)
    granted = 0
    lock = threading.Lock()

    def claim():
        nonlocal granted
        try:
            budget.reserve_credits(1)
            with lock:
                granted += 1
        except BudgetExceeded:
            pass

    with ThreadPoolExecutor(max_workers=50) as pool:
        list(pool.map(lambda _: claim(), range(200)))
    assert granted <= budget.max_credits
    assert budget.credits_used <= budget.max_credits


def test_llm_call_cap_is_atomic_under_concurrency():
    budget = Budget(max_llm_calls=25)
    granted = 0
    lock = threading.Lock()

    def claim():
        nonlocal granted
        try:
            budget.start_llm_call()
            with lock:
                granted += 1
        except BudgetExceeded:
            pass

    with ThreadPoolExecutor(max_workers=50) as pool:
        list(pool.map(lambda _: claim(), range(200)))
    assert granted <= budget.max_llm_calls
    assert budget.llm_calls <= budget.max_llm_calls


# ----- Filling the database through problem reports (OWASP API4:2023) -----
# Each address may send 10 reports a minute, and a guest is known only by an address that
# can be faked, so only a limit for everyone together holds. Supabase's free database
# turns read-only at 500 MB, and then no run can be counted or started.


def test_reports_from_many_addresses_cannot_fill_the_database(tmp_path):
    app = create_app(
        services_factory(tmp_path), usage=fresh_usage(), sign_in=disabled_sign_in(), salt="s"
    )
    client = TestClient(app)
    sent = {"company": "Acme", "line": "A line", "reason": "wrong", "note": ""}

    answers = [
        client.post("/api/report", json=sent, headers={"CF-Connecting-IP": f"203.0.113.{n}"})
        for n in range(1, REPORTS_PER_HOUR_ALL + 21)
    ]

    assert [a.status_code for a in answers[:REPORTS_PER_HOUR_ALL]] == [200] * REPORTS_PER_HOUR_ALL
    assert {a.status_code for a in answers[REPORTS_PER_HOUR_ALL:]} == {429}
    assert answers[-1].json() == {"error": TOO_MANY_REPORTS}
    assert len(app.state.reports.rows) == REPORTS_PER_HOUR_ALL
