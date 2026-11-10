"""How many people can the site hold at once? (2026-11-06.)

    uv run --no-project --python 3.12 --with pgserver --with httpx python evals/load_test.py \\
        [people, default 10,25,50,100,200,400] [seconds per step]
    (same command) --pages [address, default this computer]

Runs on this computer and costs nothing: the real app and SQL on a temporary database, kept
to Render's free 10% of a CPU and 512 MB (Linux with systemd). pgserver needs Python 3.12;
the server itself uses the project's. Fake search and AI take as long as the real ones
(evals/load_test_server.py); hourly limits are off, to find the server's limit rather than
theirs. Simulated people arrive at random, read for a while, and use every feature at
random, all the time, so they're busier than real visitors.

--pages is 10 visitors for a minute loading only the page, its files and /health: no
sign-in, nothing that spends. Given an address, it checks that site. Results on this
computer are a rough guide: Render's CPU may be slower.
"""

import asyncio
import collections
import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import httpx

PORT = 8765
ADDRESS = f"http://127.0.0.1:{PORT}"
UNIT = "firmfinds-load"
ROOT = Path(__file__).parent.parent
DEFAULT_PEOPLE = "10,25,50,100,200,400"
DEFAULT_SECONDS = 150
PAGE_FILES = ("/static/style.css", "/static/app.js", "/static/display-settings.js")
SIGNED_IN_SHARE = 0.6
TOO_MANY_FAILURES = 0.25
STOP_SERVER = ["systemctl", "--user", "stop", f"{UNIT}.scope"]
SHOWN_KINDS = ("page", "quick", "lookup", "jobs", "research", "discover", "ask")
COMPANIES = (
    ("Acme", "acme.example"),
    ("Datadog", "datadoghq.com"),
    ("Apple", "apple.com"),
    ("Zalo", "zalo.me"),
    ("Nubank", "nubank.com.br"),
    ("Canva", "canva.com"),
    ("Notion", "notion.so"),
)
NAMES_TO_LOOK_UP = ("Apple", "Microsoft", "Nvidia", "Starbucks", "Some Local Bakery", "Notion")
ACTIONS = {
    "read": 20,
    "research": 12,
    "discover": 6,
    "jobs": 14,
    "save job": 7,
    "save company": 5,
    "saved lists": 10,
    "open brief": 10,
    "ask": 6,
    "settings": 4,
    "report": 2,
    "look up": 8,
}
# Supabase stand-ins, as for tests/security/test_database.py.
SUPABASE_STANDINS = """
create schema if not exists auth;
create table if not exists auth.users (id uuid primary key);
do $$ begin
  if not exists (select from pg_roles where rolname = 'anon') then create role anon; end if;
  if not exists (select from pg_roles where rolname = 'authenticated') then
    create role authenticated;
  end if;
end $$;
grant usage on schema public to anon, authenticated;
alter default privileges in schema public grant all on tables to anon, authenticated;
"""


def percentile(values: list[float], share: float) -> float | None:
    """The value `share` of the way up the sorted values; None with no values."""
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * share))], 2)


@dataclass
class Results:
    """Each kind of request's times and answers; -1 is a timeout or a dropped connection."""

    seconds: dict[str, list[float]] = field(default_factory=lambda: collections.defaultdict(list))
    answers: dict[str, collections.Counter] = field(
        default_factory=lambda: collections.defaultdict(collections.Counter)
    )
    unexpected: collections.Counter = field(default_factory=collections.Counter)

    def record(self, kind: str, seconds: float, status: int, note: str = "") -> None:
        self.seconds[kind].append(seconds)
        self.answers[kind][status] += 1
        if status != 200 and not (kind in ("research", "discover") and status == 429):
            self.unexpected[f"{kind} {status} {note[:70]}"] += 1

    def total(self) -> int:
        return sum(sum(counts.values()) for counts in self.answers.values())

    def failures(self) -> int:
        return sum(
            count
            for counts in self.answers.values()
            for status, count in counts.items()
            if status == -1 or status >= 500
        )

    def refused(self, kind: str) -> str:
        counts = self.answers[kind]
        return f"{counts[429]}/{sum(counts.values())}"


async def request(
    client, results, kind, method, path, headers, timeout=30, **options
) -> httpx.Response | None:
    started = time.perf_counter()
    try:
        answer = await client.request(method, path, headers=headers, timeout=timeout, **options)
    except httpx.HTTPError as error:
        results.record(kind, time.perf_counter() - started, -1, type(error).__name__)
        return None
    note = answer.text if answer.status_code >= 400 else ""
    results.record(kind, time.perf_counter() - started, answer.status_code, note)
    return answer


async def stream(client, results, kind, path, headers) -> None:
    """A run's live progress, read to its end, as the page does. An error event is a failure."""
    started = time.perf_counter()
    try:
        timeout = httpx.Timeout(30, read=240)
        async with client.stream("GET", path, headers=headers, timeout=timeout) as answer:
            if answer.status_code != 200:
                note = (await answer.aread()).decode()
                results.record(kind, time.perf_counter() - started, answer.status_code, note)
                return
            tail = ""
            async for chunk in answer.aiter_text():
                tail = (tail + chunk)[-3000:]
    except httpx.HTTPError as error:
        results.record(kind, time.perf_counter() - started, -1, type(error).__name__)
        return
    status = 599 if "event: error" in tail else 200
    results.record(kind, time.perf_counter() - started, status, tail[-70:])


@dataclass
class Person:
    """One simulated person: signed in with the same account on every visit, or a guest."""

    client: httpx.AsyncClient
    results: Results
    rng: random.Random
    headers: dict[str, str]
    signed_in: bool

    async def get(self, kind: str, path: str) -> httpx.Response | None:
        return await request(self.client, self.results, kind, "GET", path, self.headers)

    async def send(self, method: str, path: str, sent: dict) -> httpx.Response | None:
        return await request(
            self.client, self.results, "quick", method, path, self.headers, json=sent
        )

    async def run(self, kind: str, path: str) -> None:
        await stream(self.client, self.results, kind, path, self.headers)

    async def visit(self, stop: float) -> None:
        await self.get("page", "/")
        await asyncio.gather(*(self.get("files", path) for path in PAGE_FILES))
        await self.get("quick", "/api/settings")
        await self.get("quick", "/api/limits")
        for _ in range(self.rng.randint(2, 9)):
            await asyncio.sleep(min(self.rng.lognormvariate(math.log(14), 0.8), 90))
            if time.monotonic() > stop:
                return
            await self.act()
            await self.get("quick", "/api/limits")

    async def act(self) -> None:
        action = self.rng.choices(list(ACTIONS), list(ACTIONS.values()))[0]
        if self.signed_in or action in (
            "read",
            "research",
            "discover",
            "jobs",
            "report",
            "look up",
        ):
            await getattr(self, "do_" + action.replace(" ", "_"))()

    async def do_read(self) -> None:
        await self.get("page", self.rng.choice(("/", "/saved")))

    async def do_look_up(self) -> None:
        await self.get("lookup", f"/api/website?company={quote(self.rng.choice(NAMES_TO_LOOK_UP))}")

    async def do_research(self) -> None:
        name, website = self.rng.choice(COMPANIES)
        await self.get("lookup", f"/api/website?company={name}")
        await self.run("research", f"/api/research?company={name}&website={website}")

    async def do_discover(self) -> None:
        industry = self.rng.choice(("software", "fintech", "retail"))
        location = self.rng.choice(("Chicago", "Vietnam", "Germany"))
        await self.run("discover", f"/api/discover?industry={industry}&location={location}")

    async def do_jobs(self) -> None:
        field_name = quote(self.rng.choice(("data analyst", "design", "sales")))
        await self.get("jobs", f"/api/jobs?field={field_name}")

    async def do_save_job(self) -> None:
        url = f"https://jobs.example/{self.rng.randrange(40)}"
        job = {"title": "Analyst", "company": "Acme", "url": url, "card": {"pay": "$1"}}
        saved = await self.send("POST", "/api/saved-jobs", job)
        await self.get("quick", "/api/saved-jobs")
        if saved is not None and saved.status_code == 200 and self.rng.random() < 0.3:
            await self.get_delete(f"/api/saved-jobs/{saved.json()['id']}")

    async def get_delete(self, path: str) -> None:
        await request(self.client, self.results, "quick", "DELETE", path, self.headers)

    async def do_save_company(self) -> None:
        company = {"name": f"Co {self.rng.randrange(40)}", "website": "https://co.example"}
        await self.send("POST", "/api/saved-companies", company)
        await self.get("quick", "/api/saved-companies")

    async def do_saved_lists(self) -> None:
        await self.get("quick", "/api/saved-jobs")
        await self.get("quick", "/api/saved-companies")

    async def do_open_brief(self) -> None:
        listed = await self.get("quick", "/api/briefs")
        if listed is not None and listed.status_code == 200 and listed.json()["briefs"]:
            brief = self.rng.choice(listed.json()["briefs"])
            await self.get("quick", f"/api/briefs/{brief['id']}")

    async def do_ask(self) -> None:
        await request(
            self.client,
            self.results,
            "ask",
            "POST",
            "/api/ask",
            self.headers,
            timeout=240,
            json={"question": "Who is the CEO?"},
        )

    async def do_settings(self) -> None:
        theme = {"theme": self.rng.choice(("system", "light", "dark"))}
        await self.send("PUT", "/api/account/settings", theme)

    async def do_report(self) -> None:
        report = {"company": "Acme", "line": "A line.", "reason": "wrong", "note": "Looks off."}
        await self.send("POST", "/api/report", report)


def make_person(client, results, rng: random.Random, accounts: list[str], number: int) -> Person:
    if rng.random() < SIGNED_IN_SHARE:
        account = {"Authorization": f"Bearer acct-{accounts[number]}"}
        return Person(client, results, rng, account, True)
    address = f"10.{rng.randrange(255)}.{rng.randrange(255)}.{rng.randrange(1, 255)}"
    return Person(client, results, rng, {"CF-Connecting-IP": address}, False)


async def on_the_site(person: Person, stop: float) -> None:
    await asyncio.sleep(person.rng.uniform(0, 25))
    while time.monotonic() < stop:
        await person.visit(stop)
        await asyncio.sleep(person.rng.uniform(0, 2))


async def one_step(people: int, seconds: int, accounts: list[str]) -> Results:
    results = Results()
    stop = time.monotonic() + seconds
    limits = httpx.Limits(max_connections=None, max_keepalive_connections=None)
    async with httpx.AsyncClient(base_url=ADDRESS, limits=limits) as client:
        crowd = [
            make_person(client, results, random.Random(1000 * people + n), accounts, n)
            for n in range(people)
        ]
        await asyncio.gather(*(on_the_site(person, stop) for person in crowd))
    return results


def peak_memory_mb() -> int:
    shown = subprocess.run(
        ["systemctl", "--user", "show", f"{UNIT}.scope", "-p", "MemoryPeak", "--value"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    return round(int(shown) / 1_000_000) if shown.isdigit() else 0


def print_step(people: int, results: Results) -> None:
    total = results.total()
    print(
        f"\n{people} people: {total} requests, {results.failures()} failed, "
        f"peak memory {peak_memory_mb()} MB; refused: "
        f"briefs {results.refused('research')}, company searches {results.refused('discover')}"
    )
    for kind in SHOWN_KINDS:
        if times := results.seconds.get(kind):
            print(
                f"  {kind:9} {len(times):>5} answers, half under {percentile(times, 0.5)} s, "
                f"95% under {percentile(times, 0.95)} s"
            )
    for problem, count in results.unexpected.most_common(5):
        print(f"  {count} × {problem}")


async def wait_for_server(server: subprocess.Popen) -> bool:
    async with httpx.AsyncClient() as client:
        for _ in range(120):
            if server.poll() is not None:
                return False
            try:
                if (await client.get(f"{ADDRESS}/health", timeout=3)).status_code == 200:
                    return True
            except httpx.HTTPError:
                await asyncio.sleep(1)
    return False


async def climb(steps: list[int], seconds: int, accounts: list[str], server) -> None:
    for people in steps:
        results = await one_step(people, seconds, accounts)
        print_step(people, results)
        if server.poll() is not None or results.failures() / max(results.total(), 1) > (
            TOO_MANY_FAILURES
        ):
            print("Stopped: the server is down, or too many requests failed.")
            return


async def page_visitor(client, results, rng: random.Random, stop: float) -> None:
    await asyncio.sleep(rng.uniform(0, 10))
    while time.monotonic() < stop:
        await request(client, results, "page", "GET", "/", {})
        await asyncio.gather(
            *(request(client, results, "files", "GET", path, {}) for path in PAGE_FILES)
        )
        await request(client, results, "health", "GET", "/health", {})
        await asyncio.sleep(rng.uniform(5, 15))


async def pages_only(address: str, visitors: int = 10, seconds: int = 60) -> None:
    results = Results()
    stop = time.monotonic() + seconds
    headers = {"User-Agent": "FirmFinds-capacity-check"}
    async with httpx.AsyncClient(
        base_url=address, headers=headers, follow_redirects=True
    ) as client:
        await asyncio.gather(
            *(page_visitor(client, results, random.Random(n), stop) for n in range(visitors))
        )
    for kind, times in results.seconds.items():
        print(
            f"{kind:7} {len(times):>4} answers, half under {percentile(times, 0.5)} s, "
            f"95% under {percentile(times, 0.95)} s"
        )
    print(
        f"{results.total()} requests, {results.failures()} failed: {results.unexpected or 'none'}"
    )


def start_database(accounts: list[str]):
    """A temporary Postgres shaped like Supabase enough for db/schema.sql."""
    import pgserver

    folder = tempfile.mkdtemp(prefix="firmfinds-load-db-")
    database = pgserver.get_server(folder, cleanup_mode="delete")
    if "host=/" not in database.get_uri():
        raise RuntimeError("The load test only uses a database on this computer.")
    database.psql(SUPABASE_STANDINS)
    for name in ("schema.sql", "known_websites.sql"):
        database.psql((ROOT / "db" / name).read_text())
    rows = ",".join(f"('{account}')" for account in accounts)
    database.psql(f"insert into auth.users (id) values {rows};")
    return database, folder


def start_limited_server(database_url: str, log: Path) -> subprocess.Popen:
    command = [
        "systemd-run",
        "--user",
        "--scope",
        "--collect",
        f"--unit={UNIT}",
        "-p",
        "CPUQuota=10%",
        "-p",
        "MemoryMax=512M",
        "-p",
        "MemorySwapMax=0",
        str(ROOT / ".venv" / "bin" / "python"),
        str(ROOT / "evals" / "load_test_server.py"),
        str(PORT),
        database_url,
    ]
    env = os.environ | {"PYTHONPATH": str(ROOT)}
    with log.open("w") as output:
        return subprocess.Popen(command, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)


def main(arguments: list[str]) -> int:
    pages = arguments[:1] == ["--pages"]
    if pages and len(arguments) > 1:
        asyncio.run(pages_only(arguments[1]))
        return 0
    steps = [
        int(n) for n in (arguments[0] if arguments and not pages else DEFAULT_PEOPLE).split(",")
    ]
    seconds = int(arguments[1]) if len(arguments) > 1 else DEFAULT_SECONDS
    accounts = [str(uuid.uuid4()) for _ in range(max(steps))]
    database, folder = start_database(accounts)
    log = Path(tempfile.mkdtemp(prefix="firmfinds-load-log-")) / "server.log"
    server = start_limited_server(database.get_uri(), log)
    try:
        if not asyncio.run(wait_for_server(server)):
            print(f"The server didn't start; see {log}")
            return 1
        if pages:
            asyncio.run(pages_only(ADDRESS))
        else:
            asyncio.run(climb(steps, seconds, accounts, server))
    finally:
        if server.poll() is None:
            subprocess.run(STOP_SERVER, check=False)
            server.wait(10)
        database.cleanup()
        shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
