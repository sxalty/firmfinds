"""The load test's own rules: it can't reach a live service, and it counts fairly."""

import pytest

from evals.load_test import Results, percentile
from evals.load_test_server import only_this_computer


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
    results.record("research", 1, 429, "All slots are full")
    results.record("research", 1, 200)
    results.record("quick", 1, -1, "ReadTimeout")
    results.record("page", 1, 500, "boom")

    assert results.failures() == 2
    assert results.refused("research") == "1/2"
    assert results.total() == 4
    assert not any(problem.startswith("research") for problem in results.unexpected)
