"""The search cache's SQL against a real Supabase database, only when TEST_DATABASE_URL is
set; skipped otherwise. It saves one result under a made-up key and deletes it after."""

import os
import secrets

import pytest

from firmfinds.accounts.usage import PostgresStore
from firmfinds.core.shared_searches import SharedSearches

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")


def test_a_saved_search_comes_back_until_it_is_too_old():
    store = PostgresStore(DATABASE_URL or "")
    shared = SharedSearches(store)
    key = f"test-{secrets.token_hex(8)}"
    try:
        shared.save(key, {"results": [{"url": "https://a.example"}]})

        assert shared.get(key, 24 * 3600) == {"results": [{"url": "https://a.example"}]}
        assert shared.get(f"{key}-other", 24 * 3600) is None
        store.run(
            "UPDATE search_cache SET saved_at = now() - interval '25 hours' WHERE key = %s",
            (key,),
        )
        assert shared.get(key, 24 * 3600) is None
    finally:
        store.run("DELETE FROM search_cache WHERE key = %s", (key,))
