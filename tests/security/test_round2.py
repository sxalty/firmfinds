"""Round 2 of the abuse review: checks aimed at the defenses added in round 1 (shared
pools, per-person run slots, the visitor address, counted lookups, the answer cap, and
fast patterns). Each test asserts the safe behaviour, so a failing test is a hole."""

import concurrent.futures
import importlib
import pkgutil
import re
import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import firmfinds
from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Person, Usage, guest
from firmfinds.ai.language_model import MAX_ANSWER_TOKENS
from firmfinds.ai.lumen import lumen_chat
from firmfinds.web.app import create_app
from tests.fakes import FakeLLM, FakeSearch, posting_text
from tests.security.harness import services_factory


class Clock:
    def __init__(self):
        self.now = datetime(2026, 10, 23, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def app_with(tmp_path, store=None, **factory):
    usage = Usage(store or MemoryStore(), lambda: None)
    app = create_app(
        services_factory(tmp_path, **factory), usage=usage, sign_in=SignIn(None), salt="s"
    )
    return app, TestClient(app), usage


def research(client, **headers):
    """A prep sheet for a pasted posting at Acme: the posting is read first (a website
    lookup), then the sheet's run starts (one use)."""
    read = client.post("/api/prep/posting", json={"text": posting_text()}, headers=headers)
    params = {"posting": read.json()["token"], "company": "Acme", "website": "acme.example"}
    return client.get("/api/prep", params=params, headers=headers)


# ----- Run slots: refused or failed runs give everything back (OWASP API4:2023) -----


def test_a_refused_run_takes_no_slot_and_records_no_use(tmp_path):
    app, client, usage = app_with(tmp_path)
    for _ in range(3):
        research(client)

    refused = research(client)

    assert refused.status_code == 429
    assert sum(row["kind"] == "research" for row in usage.store.rows) == 3
    assert not app.state.server.runs.busy()


def test_a_run_that_crashes_gives_its_slot_back(tmp_path):
    class Crashing(FakeSearch):
        def search(self, query, step):
            raise RuntimeError("boom")

        def extract(self, urls, step):
            raise RuntimeError("boom")

    app, client, _ = app_with(tmp_path, search=Crashing())

    research(client)

    assert not app.state.server.runs.busy()
    assert app.state.server.runs.running == set()  # no key left behind (memory)


# ----- Who is who: one visitor can't become many (X-Forwarded-For CVEs 2025-2026) -----


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("1.2.3.4", "::ffff:1.2.3.4"),  # IPv4 written in IPv6 form
        ("1.2.3.4", " 1.2.3.4 "),  # spaces
        ("2001:db8::1", "2001:DB8:0:0::1"),  # case and zero compression
        ("2001:db8::1", "2001:db8::abcd"),  # same /64 network
        ("fe80::1", "fe80::1%eth0"),  # zone id
    ],
)
def test_one_address_written_differently_is_one_guest(first, second):
    assert guest(first, "s") == guest(second, "s")


def test_a_huge_or_garbled_forwarded_header_is_a_plain_guest_not_an_error(tmp_path):
    _, client, _ = app_with(tmp_path)

    for value in ("," * 5000, "x" * 60_000, "1.2.3.4,,, ,", "\t\x00", "[::1]:80, ;;"):
        response = client.get("/api/limits", headers={"X-Forwarded-For": value})
        assert response.status_code == 200, value[:20]
        assert response.json()["signed_in"] is False


# ----- Website lookups (Denial of Wallet, Kelly et al. 2021) -----


def test_simultaneous_lookups_from_one_guest_stay_within_the_pool(tmp_path):
    class NeverFound(FakeLLM):
        def structured(self, schema, system, user, step):
            raise RuntimeError("no suggestions")  # forces the paid fallback every time

    search = FakeSearch()
    _, client, usage = app_with(tmp_path, search=search, llm=NeverFound(), site="name_not_on_page")

    def lookup(n):
        return client.get("/api/website", params={"company": f"Nope {n}"}).status_code

    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        codes = list(pool.map(lookup, range(40)))

    kinds = [row["kind"] for row in usage.store.rows]
    assert kinds.count("lookup") <= usage.pools["lookups"].per_guest
    assert kinds.count("lookup_search") <= usage.pools["lookup searches"].per_guest
    assert len(search.queries) == kinds.count("lookup_search")  # every paid search counted
    assert 500 not in codes


def test_paid_lookup_searches_stop_at_the_credit_reserve(tmp_path):
    search = FakeSearch()
    usage = Usage(MemoryStore(), lambda: 10)  # Tavily nearly used up this month
    app = create_app(
        services_factory(tmp_path, search=search, site="name_not_on_page"),
        usage=usage,
        sign_in=SignIn(None),
        salt="s",
    )

    TestClient(app).get("/api/website", params={"company": "Nope"})

    assert search.queries == []


# ----- Window edges -----


def test_the_hourly_and_daily_windows_hold_at_their_exact_edges():
    clock = Clock()
    usage = Usage(MemoryStore(), lambda: None, clock=clock)
    account = Person(user_id="u")
    for _ in range(6):
        assert usage.try_start(account, "research") is None
    clock.now += timedelta(minutes=59, seconds=59)
    assert isinstance(usage.try_start(account, "research"), str)  # 1 s early: still full
    clock.now += timedelta(seconds=1)
    assert usage.try_start(account, "research") is None  # exactly an hour: one is back

    everyone = Usage(MemoryStore(), lambda: None, clock=clock)
    for n in range(40):
        everyone.store.record_start(Person(user_id=f"u{n}"), "research", clock.now)
    clock.now += timedelta(hours=23, minutes=59)
    assert isinstance(everyone.try_start(Person(user_id="late"), "research"), str)
    clock.now += timedelta(minutes=1)
    assert everyone.try_start(Person(user_id="late"), "research") is None


# ----- Every AI answer is capped (Engorgio, ICLR 2025; OWASP LLM10:2025) -----


def test_the_answer_cap_reaches_the_ai_connection():
    assert lumen_chat("sk-test", "qwen3.8-flash").max_tokens == MAX_ANSWER_TOKENS


# ----- Odd input never becomes a server error (OWASP API4:2023) -----


@pytest.mark.parametrize(
    "path",
    [
        "/api/prep?posting=%00&company=%00&website=%00",
        "/api/prep?posting=x&company=" + "A" * 9000,
        "/api/website?company=" + "%F0%9F%92%A5" * 2000,
        "/api/prep-packs/" + "9" * 500,
        "/api/prep?posting=x&company=Acme&website=https://" + "a." * 3000 + "com",
    ],
)
def test_odd_query_values_get_a_plain_answer_never_a_server_error(tmp_path, path):
    _, client, _ = app_with(tmp_path)

    assert client.get(path).status_code < 500


# ----- Every pattern stays fast on hostile text (SoK: ReDoS, 2024) -----

PIECES = [
    "a",
    "1",
    " ",
    ".",
    ",",
    "-",
    "+",
    "@",
    "(",
    ")",
    "[",
    "]",
    "a.",
    "1,",
    "+1 1",
    "[a](",
    "a@",
]


def every_pattern() -> dict[str, re.Pattern]:
    found = {}
    for info in pkgutil.walk_packages(firmfinds.__path__, "firmfinds."):
        for value in vars(importlib.import_module(info.name)).values():
            if isinstance(value, re.Pattern):
                found.setdefault(value.pattern, value)
    return found


def test_no_pattern_in_the_app_is_slow_on_hostile_text():
    slow = []
    for pattern in every_pattern().values():
        for piece in PIECES:
            for prefix, suffix in (("", ""), ("", "!"), ("[a](", ""), ("+1 ", ")")):
                text = prefix + piece * (6000 // len(piece)) + suffix
                started = time.perf_counter()
                list(pattern.finditer(text))
                if (took := time.perf_counter() - started) > 0.5:
                    slow.append((pattern.pattern[:40], repr(piece), round(took, 2)))

    assert slow == []


# ----- Cheap routes can't be used to flood the database (OWASP API4:2023) -----


def test_asking_for_uses_left_in_a_loop_is_slowed_without_reading_the_database(tmp_path):
    class CountingStore(MemoryStore):
        reads = 0

        def starts_since(self, person, since, kinds):
            CountingStore.reads += 1
            return super().starts_since(person, since, kinds)

    _, client, _ = app_with(tmp_path, store=CountingStore())

    codes = [client.get("/api/limits").status_code for _ in range(100)]

    assert codes.count(200) == 30 and codes.count(429) == 70
    assert CountingStore.reads == 30


def test_made_up_addresses_cannot_grow_the_request_counter_without_end():
    from firmfinds.web.server import RequestRate

    rate = RequestRate(per_minute=30, max_visitors=100)
    for n in range(10_000):
        rate.allow(f"guest:{n}")

    assert len(rate.recent) == 100


def test_the_database_uses_a_small_shared_pool_of_connections():
    from firmfinds.accounts.usage import MAX_DATABASE_CONNECTIONS, PostgresStore

    store = PostgresStore("postgresql://user:password@127.0.0.1:1/none")
    pool = store.pool()
    try:
        assert pool.max_size == MAX_DATABASE_CONNECTIONS <= 4
    finally:
        pool.close()
