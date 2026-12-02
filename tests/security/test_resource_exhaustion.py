"""Attacks that try to overload the app or burn paid resources without exceeding a
per-person use. Each test asserts the SAFE outcome; a FAILING test marks a vulnerability.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

from firmfinds.core.budget import Budget, BudgetExceeded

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
