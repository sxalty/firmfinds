"""The database's own lock on accounts' rows (row-level security, 2026-12-01): a query run
as an account reaches only that account's briefs, prep sheets and settings, even when the
query forgets to name the account.

Runs only when TEST_DATABASE_URL points at a throwaway Postgres built from db/schema.sql
(never the live one: it adds and deletes made-up accounts in auth.users), connected as a
role that isn't a superuser, as on Supabase; skipped otherwise."""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import sql

from firmfinds.accounts.briefs import PostgresBriefs
from firmfinds.accounts.prep_packs import PostgresPacks
from firmfinds.accounts.settings import PostgresSettings
from firmfinds.accounts.usage import PostgresStore

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL not set")

PACK = {"company": "Acme", "role": "Intern", "markdown": "# Intern at Acme"}


@pytest.fixture
def store() -> Iterator[PostgresStore]:
    store = PostgresStore(DATABASE_URL or "")
    yield store
    if store._pool is not None:
        store._pool.close()


@pytest.fixture
def accounts(store) -> Iterator[tuple[str, str]]:
    """Two made-up accounts, A and B, each with a brief, a prep sheet and settings."""
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    for user in (a, b):
        store.run("INSERT INTO auth.users (id) VALUES (%s)", (user,))
        PostgresBriefs(store).save(user, "Acme", {"markdown": f"brief of {user}"})
        PostgresPacks(store).save(user, "https://jobs.example/1", PACK | {"owner": user})
        PostgresSettings(store).save(user, {"theme": "dark"})
    yield a, b
    store.run("DELETE FROM auth.users WHERE id = ANY(%s::uuid[])", ([a, b],))


TABLES = ["saved_briefs", "prep_packs", "user_settings"]


def owners(store: PostgresStore, table: str, a: str, b: str) -> list[str]:
    """Whose rows the table holds among A and B, read as the owner."""
    query = sql.SQL("SELECT user_id::text FROM {} WHERE user_id = ANY(%s::uuid[])")
    rows = store.run(query.format(sql.Identifier(table)), ([a, b],))
    return sorted(user for (user,) in rows)


@pytest.mark.parametrize("table", TABLES)
def test_a_read_without_the_account_filter_still_sees_only_the_account(store, accounts, table):
    a, _ = accounts

    query = sql.SQL("SELECT user_id::text FROM {}").format(sql.Identifier(table))
    rows = store.run_as(a, query, ())

    assert rows == [(a,)]


@pytest.mark.parametrize("table", TABLES)
def test_a_change_without_the_account_filter_leaves_other_accounts_alone(store, accounts, table):
    a, b = accounts
    column = {"saved_briefs": "brief", "prep_packs": "pack", "user_settings": "settings"}[table]

    change = sql.SQL("UPDATE {} SET {} = '{{}}'::jsonb RETURNING user_id::text")
    changed = store.run_as(a, change.format(sql.Identifier(table), sql.Identifier(column)), ())

    assert changed == [(a,)]
    read = sql.SQL("SELECT {} FROM {} WHERE user_id = %s")
    [(untouched,)] = store.run(read.format(sql.Identifier(column), sql.Identifier(table)), (b,))
    assert untouched != {}


@pytest.mark.parametrize("table", TABLES)
def test_a_delete_without_the_account_filter_deletes_only_the_accounts_rows(store, accounts, table):
    a, b = accounts

    store.run_as(a, sql.SQL("DELETE FROM {}").format(sql.Identifier(table)), ())

    assert owners(store, table, a, b) == [b]


def test_an_account_cannot_write_a_row_under_another_account(store, accounts):
    a, b = accounts

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        store.run_as(
            a,
            "INSERT INTO user_settings (user_id, settings) VALUES (%s, '{}')"
            " ON CONFLICT (user_id) DO UPDATE SET settings = excluded.settings",
            (b,),
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        store.run_as(a, "UPDATE prep_packs SET user_id = %s", (b,))

    assert PostgresSettings(store).get(b)["theme"] == "dark"
    assert owners(store, "prep_packs", a, b) == sorted([a, b])


def test_the_account_role_cannot_touch_uses_or_the_shared_tables(store, accounts):
    a, _ = accounts
    for table in ("usage_events", "run_stats", "shared_links", "search_cache", "known_websites"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
            store.run_as(a, query, ())


def test_without_an_account_nothing_is_visible(store, accounts):
    assert store.run_as("", "SELECT count(*) FROM prep_packs", ()) == [(0,)]


def test_the_connection_is_the_owner_again_after_an_accounts_query(store, accounts):
    a, _ = accounts
    owner = store.run("SELECT current_user", ())

    store.run_as(a, "SELECT 1", ())
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        store.run_as(a, "SELECT count(*) FROM usage_events", ())

    assert store.run("SELECT current_user", ()) == owner
    [(account,)] = store.run("SELECT current_setting('firmfinds.user_id', true)", ())
    assert not account


def test_the_real_stores_work_as_the_account(store, accounts):
    a, b = accounts
    packs, briefs, settings = PostgresPacks(store), PostgresBriefs(store), PostgresSettings(store)

    [saved] = packs.recent(a)
    assert packs.get(a, saved.id)["owner"] == a
    assert packs.get(b, saved.id) is None  # A's sheet, asked for by B
    assert not packs.delete(b, saved.id)
    assert packs.texts(a) == ["# Intern at Acme"]
    assert briefs.latest(a, "ACME")[0] == {"markdown": f"brief of {a}"}
    settings.save(a, {"theme": "light"})
    assert settings.get(a)["theme"] == "light" and settings.get(b)["theme"] == "dark"
    assert packs.delete(a, saved.id) and packs.recent(a) == []
    assert briefs.delete_all(a) == 1 and briefs.latest(b, "Acme") is not None


def test_saving_again_replaces_the_row_and_the_newest_comes_first(store, accounts):
    a, _ = accounts
    packs, briefs = PostgresPacks(store), PostgresBriefs(store)
    briefs.save(a, "ACME", {"markdown": "new"})
    assert briefs.latest(a, "acme")[0] == {"markdown": "new"}  # one per company, any case

    [first] = packs.recent(a)
    later = datetime.now(UTC) + timedelta(minutes=1)
    second = packs.save(a, "https://jobs.example/2", PACK, now=later)
    assert [pack.id for pack in packs.recent(a)] == [second, first.id]  # newest first
    again = packs.save(
        a, "https://jobs.example/1", PACK | {"n": 2}, now=later + timedelta(minutes=1)
    )
    assert again == first.id and packs.get(a, first.id)["n"] == 2
    assert [pack.id for pack in packs.recent(a)] == [first.id, second]  # saved again: newest


def test_deleting_an_account_removes_all_of_it_and_nothing_of_anyone_elses(store, accounts):
    a, b = accounts

    PostgresSettings(store).delete_account(a)

    for table in TABLES:
        assert owners(store, table, a, b) == [b]
    assert store.run("SELECT count(*) FROM auth.users WHERE id = %s", (a,)) == [(0,)]
