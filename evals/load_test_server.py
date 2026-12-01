"""The server evals/load_test.py measures: the real app and its real SQL, with fake search,
AI and job sources that take as long as the real ones, and no hourly limits. Live keys are
blanked and anything but this computer is refused, so it can't reach a live service.

Started by evals/load_test.py, which keeps it to Render's free CPU and memory.
"""

import os
import random
import socket
import sys
import tempfile
import time
from pathlib import Path

LIVE_SETTINGS = (
    "TAVILY_API_KEY",
    "LUMEN_API_KEY",
    "SUPABASE_URL",
    "SUPABASE_PUBLISHABLE_KEY",
    "ADMIN_USER_IDS",
    "DATABASE_URL",
)
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1", "")
LIMIT_KINDS = {
    "USES": ("SIGNED_IN", "GUEST", "ALL_GUESTS", "ALL"),
    "LOOKUPS": ("SIGNED_IN", "GUEST", "ALL_GUESTS", "ALL"),
    "LOOKUP_SEARCHES": ("SIGNED_IN", "GUEST", "ALL_GUESTS", "ALL"),
}
NO_LIMIT = "10000000"
DATABASE_SECONDS = 0.03  # assumed network time to Supabase; a local database has none
AI_SECONDS = (5, 13)  # paced so a brief takes about as long as a real one
SEARCH_SECONDS = (0.4, 1.2)
READ_SECONDS = (0.3, 1.0)
SITE_SECONDS = (0.2, 0.8)
JOB_SECONDS = (0.5, 2)  # a careers board's answer
PAGES_READ_PER_CALL = 4
WORDS = [
    "revenue",
    "growth",
    "platform",
    "customers",
    "market",
    "enterprise",
    "product",
    "announced",
    "quarter",
    "company",
    "services",
    "global",
    "team",
    "million",
    "expansion",
    "partners",
]


def only_this_computer(real_lookup):
    """A name lookup that refuses everything but this computer."""

    def lookup(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else str(host or "")
        if name not in LOCAL_HOSTS and not name.startswith("/"):
            raise OSError(f"the load test doesn't reach {name}")
        return real_lookup(host, *args, **kwargs)

    return lookup


def prepare_environment() -> None:
    """Before the app is imported, since importing it builds an app from the environment."""
    socket.getaddrinfo = only_this_computer(socket.getaddrinfo)
    for name in LIVE_SETTINGS:
        os.environ[name] = ""  # load_dotenv() never replaces a variable that is already set
    for kind, groups in LIMIT_KINDS.items():
        for group in groups:
            os.environ[f"{kind}_PER_HOUR_{group}"] = NO_LIMIT
        os.environ[f"{kind}_PER_DAY_ALL"] = NO_LIMIT
        if "ALL_GUESTS" in groups:
            os.environ[f"{kind}_PER_DAY_ALL_GUESTS"] = NO_LIMIT
    os.environ["CREDIT_RESERVE"] = "1"


def pause(seconds: tuple[float, float]) -> None:
    time.sleep(random.uniform(*seconds))


def slow_services(runs_dir: Path):
    """What the app calls for a run: fake search and AI, at the real ones' pace."""
    import trafilatura

    from firmfinds.core.budget import Budget
    from firmfinds.services import Services
    from tests.fakes import FakeLLM, FakeSearch, site_result

    words = random.Random(7)
    long_page = " ".join(f"{' '.join(words.choices(WORDS, k=14))}." for _ in range(320))
    paragraphs = "".join(f"<p>{' '.join(words.choices(WORDS, k=40))}.</p>" for _ in range(200))
    html = f"<html><body><article>{paragraphs}</article></body></html>"

    class SlowSearch(FakeSearch):
        def search(self, query, step):
            pause(SEARCH_SECONDS)
            return super().search(query, step)

        def extract(self, urls, step):
            pause(READ_SECONDS)
            for _ in urls[:PAGES_READ_PER_CALL]:
                trafilatura.extract(html)  # the server's own page reading: its CPU counts
            pages = super().extract(urls, step)
            return {url: f"{text} {long_page}" for url, text in pages.items()}

    class SlowLLM(FakeLLM):
        def structured(self, *args, **kwargs):
            pause(AI_SECONDS)
            return super().structured(*args, **kwargs)

        def run_agent(self, *args, **kwargs):
            pause(AI_SECONDS)
            return super().run_agent(*args, **kwargs)

    def check_site(url, name):
        pause(SITE_SECONDS)
        return site_result(url, "confirmed")

    def services(label, budget, log):
        log.runs_dir = runs_dir
        return Services(
            search=SlowSearch(),
            llm=SlowLLM(),
            budget=budget or Budget(),
            log=log,
            check_site=check_site,
        )

    return services


def no_job_board(url: str, body: dict | None = None):
    """A careers board that answers slowly that it has no such company."""
    from firmfinds.jobs.sources import JobSearchUnavailable

    pause(JOB_SECONDS)
    raise JobSearchUnavailable("no careers board in the load test")


def main(port: int, database_url: str) -> None:
    prepare_environment()

    import uvicorn

    from firmfinds.accounts.sign_in import SignIn
    from firmfinds.accounts.usage import Person, PostgresStore, Usage
    from firmfinds.web.app import create_app

    class SlowStore(PostgresStore):
        def run(self, query, values):
            time.sleep(DATABASE_SECONDS)
            return super().run(query, values)

        def run_as(self, user_id, query, values):
            time.sleep(DATABASE_SECONDS)
            return super().run_as(user_id, query, values)

    class Accounts(SignIn):
        def __init__(self):
            super().__init__(None)

        def person(self, authorization):
            if authorization and authorization.startswith("Bearer acct-"):
                return Person(user_id=authorization.removeprefix("Bearer acct-"))
            return None

    app = create_app(
        slow_services(Path(tempfile.mkdtemp(prefix="firmfinds-load-runs-"))),
        usage=Usage(SlowStore(database_url), lambda: None),
        sign_in=Accounts(),
        salt="load-test",
        admin_user_ids=set(),
        job_boards=no_job_board,
    )
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
