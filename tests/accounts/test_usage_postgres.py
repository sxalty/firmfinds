"""The real SQL against a real Postgres, only when TEST_DATABASE_URL is set (skipped
otherwise). Uses guests only, so it doesn't need Supabase accounts, and removes its rows."""

import os
import secrets
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from firmfinds.accounts.usage import PostgresStore, guest

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")


def test_the_queries_count_store_and_save_credits():
    store = PostgresStore(DATABASE_URL)
    person = guest("test", salt=secrets.token_hex(8))
    now = datetime.now(UTC)
    try:
        first = store.record_start(person, "research", now - timedelta(minutes=90))
        second = store.record_start(person, "discover", now - timedelta(minutes=10))
        store.record_credits(second, 4.0)

        starts = store.starts_since(person, now - timedelta(hours=1), ("research", "discover"))

        assert len(starts) == 1 and abs(starts[0] - (now - timedelta(minutes=10))) < timedelta(
            seconds=1
        )
        assert store.count_since(now - timedelta(hours=1), ("research", "discover")) >= 1
        assert store.count_since(now - timedelta(hours=1), ("discover",), guests_only=True) >= 1
        assert store.run("SELECT tavily_credits FROM usage_events WHERE id = %s", (second,)) == [
            (4,)
        ]
        assert first != second
    finally:
        store.run("DELETE FROM usage_events WHERE guest_hash = %s", (person.guest_hash,))


def test_dropped_connections_are_replaced_before_anyone_sees_them():
    """Regression (sweep, 2026-11-06): after the database dropped its connections, the next
    requests each failed on a dead one, though the database was fine."""
    store = PostgresStore(DATABASE_URL)
    store.run("SELECT 1", ())

    with psycopg.connect(DATABASE_URL, autocommit=True) as other:
        other.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE pid <> pg_backend_pid() AND usename = current_user"
            " AND datname = current_database()"
        )

    assert [store.run("SELECT 1", ()) for _ in range(5)] == [[(1,)]] * 5
