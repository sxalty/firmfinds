"""Build prep sheets for several pseudo accounts at once, to check they run in parallel
while each account runs one at a time, and to measure the server's memory (on
2026-10-29; prep sheets in place of the old site's briefs since 2026-11-17).

    uv run python -m evals.parallel [accounts] [--real]

Starts FirmFinds on a free local port with pseudo accounts ("account-1", "account-2", …)
and usage kept in memory, so nothing reaches Supabase. Every account pastes a short posting
and starts its sheet at the same moment; while they run, account 1 tries a second one,
which must be refused. Then it prints each sheet's time and result, and the server's peak
memory (Render's free plan has 512 MB).

Without --real, the AI and search are offline fakes that pause like real calls (free).
With --real, sheets use Lumen and Tavily on companies researched earlier today, so most
searches come from the 24-hour cache: mostly Lumen tokens, few or no Tavily credits.
"""

import json
import os
import resource
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import uvicorn

from firmfinds.accounts.sign_in import SignIn
from firmfinds.accounts.usage import MemoryStore, Person, Usage
from firmfinds.core.budget import Budget
from firmfinds.services import Services, real_services
from firmfinds.web.app import create_app
from tests.fakes import FakeLLM, FakeSearch, site_result

# Researched on 2026-10-29, so their searches are cached for a day.
COMPANIES = (
    ("Datadog", "datadoghq.com"),
    ("Qualcomm", "qualcomm.com"),
    ("Zalo", "zalo.me"),
)
FAKE_CALL_SECONDS = 0.5
# A pasted posting, long enough to be read as one (prep/posting.py wants 200 characters).
POSTING = (
    "Software Engineering Intern at {company}. Join the platform team for twelve weeks this "
    "summer. You will build and test services in Python and Go, review code with your mentor, "
    "and present a project at the end. Requirements: studying computer science, one internship "
    "or project in backend systems, and clear writing."
)
BUSY = "still running"


class PseudoAccounts(SignIn):
    """Sign-in where "Bearer account-N" is account N."""

    def __init__(self) -> None:
        super().__init__(None)

    def person(self, authorization):
        if authorization and authorization.startswith("Bearer account-"):
            return Person(user_id=authorization.removeprefix("Bearer "))
        return None


class SlowFakeLLM(FakeLLM):
    """The offline AI, pausing like a real call so runs overlap."""

    def structured(self, *args, **kwargs):
        time.sleep(FAKE_CALL_SECONDS)
        return super().structured(*args, **kwargs)

    def run_agent(self, *args, **kwargs):
        time.sleep(FAKE_CALL_SECONDS)
        return super().run_agent(*args, **kwargs)


def services_for(real: bool, runs_dir: Path):
    def make(label, budget, log):
        log.runs_dir = runs_dir
        if real:
            return real_services(label, budget, log)
        return Services(
            search=FakeSearch(),
            llm=SlowFakeLLM(),
            budget=budget or Budget(),
            log=log,
            check_site=lambda url, name: site_result(url, "confirmed"),
        )

    return make


def start_server(real: bool, accounts: int) -> str:
    for setting in ("USES_PER_HOUR_SIGNED_IN", "USES_PER_HOUR_ALL", "USES_PER_DAY_ALL"):
        os.environ[setting] = "1000"
    os.environ.setdefault("MAX_RUNS_AT_ONCE", str(accounts))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(
        services_for(real, Path(tempfile.mkdtemp())),
        usage=Usage(MemoryStore(), lambda: None),
        sign_in=PseudoAccounts(),
        salt="parallel",
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    return f"http://127.0.0.1:{port}"


def read_posting(base: str, account: str, company: str) -> str:
    """The token for a pasted posting at `company`, read as `account`."""
    request = urllib.request.Request(
        f"{base}/api/prep/posting",
        data=json.dumps({"text": POSTING.format(company=company)}).encode(),
        headers={"Authorization": f"Bearer {account}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)["token"]


def prep(base: str, account: str, company: str, website: str) -> dict:
    """One prep sheet as `account`: how long it took and how it ended."""
    started = time.monotonic()
    result: dict[str, Any] = {
        "account": account,
        "company": company,
        "status": "no result",
        "error": "",
    }
    try:
        token = read_posting(base, account, company)
        query = urllib.parse.urlencode(
            {"posting": token, "company": company, "website": website, "full": "true"}
        )
        request = urllib.request.Request(
            f"{base}/api/prep?{query}", headers={"Authorization": f"Bearer {account}"}
        )
        with urllib.request.urlopen(request, timeout=400) as response:
            kind = ""
            for raw in response:
                line = raw.decode().strip()
                if line.startswith("event: "):
                    kind = line.removeprefix("event: ")
                elif line.startswith("data: ") and kind in ("pack", "error"):
                    data = json.loads(line.removeprefix("data: "))
                    result["status"] = "sheet" if kind == "pack" else "error"
                    result["error"] = data.get("message", "") if kind == "error" else ""
    except urllib.error.HTTPError as error:
        result["status"] = f"refused ({error.code})"
        result["error"] = json.loads(error.read() or b"{}").get("error", "")
    result["seconds"] = round(time.monotonic() - started, 1)
    return result


def peak_memory_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # Linux: kilobytes


def main() -> int:
    args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    accounts = int(args[0]) if args else 5
    real = "--real" in sys.argv
    base = start_server(real, accounts)
    before = peak_memory_mb()
    print(f"{accounts} pseudo accounts, {'real AI and search' if real else 'offline fakes'}")
    print(f"Server memory before: {before:.0f} MB")

    results: list[dict] = []
    threads = []
    for n in range(1, accounts + 1):
        company, website = COMPANIES[(n - 1) % len(COMPANIES)]
        thread = threading.Thread(
            target=lambda n=n, c=company, w=website: results.append(
                prep(base, f"account-{n}", c, w)
            )
        )
        threads.append(thread)
    started = time.monotonic()
    for thread in threads:
        thread.start()
    time.sleep(3 if real else 0.6)  # every sheet has started
    second = prep(base, "account-1", *COMPANIES[1])
    for thread in threads:
        thread.join()
    total = time.monotonic() - started

    print()
    for result in sorted(results, key=lambda r: int(r["account"].split("-")[1])):
        line = f"{result['account']:<11} {result['company']:<10} {result['status']:<8}"
        print(f"{line} {result['seconds']:>6.1f} s  {result['error'][:90]}")
    print(f"{'account-1':<11} 2nd sheet  {second['status']}  {second['error'][:70]}")
    finished = sum(r["status"] == "sheet" for r in results)
    longest = max(r["seconds"] for r in results)
    print(f"\n{finished}/{accounts} prep sheets finished; all together took {total:.0f} s")
    print(f"(the longest single sheet: {longest:.0f} s, so they ran at the same time)")
    print(f"Server memory at peak: {peak_memory_mb():.0f} MB (Render free plan: 512 MB)")
    ok = finished == accounts and BUSY in second["error"]
    print("OK" if ok else "PROBLEM: see above")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
