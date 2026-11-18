"""The database against hostile text and the page's public key (pentest, 2026-10-31).

Runs only when TEST_DATABASE_URL points at a throwaway Postgres or Supabase project built
from db/schema.sql (never the live one); skipped otherwise. The page's publishable key
acts as Postgres's `anon` role, and a signed-in page as `authenticated`: SET ROLE gives
the same rights without a key. Everything happens inside transactions that are rolled
back, so nothing is left behind."""

import os
import secrets
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from firmfinds.accounts.usage import PostgresStore, guest
from firmfinds.core.models import SearchResult
from firmfinds.research.shared_links import PostgresLinks, key_of

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")

HOSTILE = [
    "x'); DROP TABLE usage_events; --",
    "Robert'); DELETE FROM saved_briefs WHERE ('1'='1",
    "%s %s %(name)s",  # the driver's own placeholders
    "\\'; SELECT pg_sleep(5); --",
    "日本語 ' \" ` ; -- /* */",
]


def app_tables(db) -> list[str]:
    rows = db.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()
    return [name for (name,) in rows]


def test_every_table_has_row_level_security_on():
    with psycopg.connect(DATABASE_URL) as db:
        rows = db.execute(
            "SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()

    assert rows and all(on for _, on in rows), rows


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_the_public_roles_can_neither_read_nor_change_any_table(role):
    """Row-level security hides rows from SELECT, UPDATE and DELETE and refuses INSERT,
    but TRUNCATE ignores it: Supabase grants both roles every privilege on new tables, so
    a role that kept TRUNCATE could empty any table, usage counts included."""
    with psycopg.connect(DATABASE_URL) as db:
        tables = app_tables(db)
        columns = {table: first_column(db, table) for table in tables}
        hidden = guest("pentest", salt=secrets.token_hex(8))
        db.execute(
            "INSERT INTO usage_events (guest_hash, kind) VALUES (%s, 'research')",
            (hidden.guest_hash,),
        )
        db.execute(f"SET LOCAL ROLE {role}")  # a fixed name from the list above
        for table in tables:
            assert sees_nothing(db, f"SELECT * FROM {table}"), table
            assert sees_nothing(db, f"DELETE FROM {table} RETURNING *"), table
            assert sees_nothing(
                db, f"UPDATE {table} SET {columns[table]} = {columns[table]} RETURNING *"
            )
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(f"TRUNCATE {table} CASCADE")
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(f"INSERT INTO {table} DEFAULT VALUES")
        db.rollback()


def sees_nothing(db, query: str) -> bool:
    """The query is refused, or finds no rows (row-level security hides them all)."""
    try:
        with db.transaction():
            return db.execute(query).fetchall() == []
    except psycopg.errors.InsufficientPrivilege:
        return True


def first_column(db, table: str) -> str:
    row = db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public'"
        " AND table_name = %s AND is_identity = 'NO' ORDER BY ordinal_position LIMIT 1",
        (table,),
    ).fetchone()
    return row[0]


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_is_stored_as_text(text):
    store = PostgresStore(DATABASE_URL)
    links = PostgresLinks(store)
    person = guest(text, salt=secrets.token_hex(8))
    started = datetime.now(UTC) - timedelta(seconds=1)
    company = f"{text} {secrets.token_hex(4)}"
    page = SearchResult(
        group="overview", query=text, url="https://acme.example/", title=text, snippet=text, score=1
    )
    try:
        links.save(company, "acme.example", [page])
        store.record_start(person, "research", datetime.now(UTC))

        found = links.get(company, "acme.example")
        assert found and found.links[0].title == text and found.links[0].snippet == text
        assert len(store.starts_since(person, started, ("research",))) == 1
    finally:
        store.run(
            "DELETE FROM shared_links WHERE company_key = %s AND domain = %s",
            key_of(company, "acme.example"),
        )
        store.run("DELETE FROM usage_events WHERE guest_hash = %s", (person.guest_hash,))
