"""Settings shared by all tests."""

import os
import socket

import pytest
from dotenv import dotenv_values, find_dotenv
from hypothesis import settings

# Property tests check what the code does, not how fast: without this, a busy computer
# (e.g. during mutation testing) failed examples that took longer than 200 ms.
settings.register_profile("firmfinds", deadline=None)
settings.load_profile("firmfinds")

# Tests run as on a fresh clone, whatever is in .env: the app calls load_dotenv() in many
# places, and importing firmfinds.web.app builds an app from the environment, which with
# the real .env meant the production database and the real Tavily key (security review,
# 2026-10-31). load_dotenv() never replaces a variable that is already set, even to "".
for name in (
    "DATABASE_URL",
    "TAVILY_API_KEY",
    "LUMEN_API_KEY",
    "SUPABASE_URL",
    "SUPABASE_PUBLISHABLE_KEY",
    "ADMIN_USER_IDS",
    # Limits opened in .env for local testing must not change what the tests check. The
    # .env is the one load_dotenv() finds, the nearest above this folder: a copy of the code
    # in a git worktree under runs/ reads the project's own (2026-11-30: 30 tests failed).
    *(key for key in dotenv_values(find_dotenv()) if "_PER_HOUR_" in key or "_PER_DAY_" in key),
):
    os.environ[name] = ""

# ----- Guard: the real Tavily API is never called from a test -----
#
# Tavily's free credits are shared by the live app. Every connection goes through
# getaddrinfo, so refusing Tavily's hosts there stops the Tavily client and urllib alike.
# A refusal can be swallowed by code that treats any error as "unknown" (the credit
# counter does), so each one is also remembered and fails the whole run at the end.

TAVILY_CALLS: list[str] = []
_real_getaddrinfo = socket.getaddrinfo


class TavilyCalled(RuntimeError):
    """A test tried to reach the real Tavily API."""


def _guarded_getaddrinfo(host, *args, **kwargs):
    name = host.decode() if isinstance(host, bytes) else str(host or "")
    if name.lower().rstrip(".").endswith("tavily.com"):
        TAVILY_CALLS.append(name)
        raise TavilyCalled(f"a test tried to reach the real Tavily API ({name})")
    return _real_getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = _guarded_getaddrinfo


def pytest_sessionfinish(session: pytest.Session) -> None:
    if TAVILY_CALLS:
        print(f"\nTavily guard tripped {len(TAVILY_CALLS)} times: {sorted(set(TAVILY_CALLS))}")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
