"""What the live site's database code asks for, read without a database: every query must
be limited to the account asking, and deleting an account must reach every table that
holds its data. The in-memory stores other tests use can't catch a Postgres query that
lost its account filter. The real-database tests need TEST_DATABASE_URL, so they don't
run by default. These check the SQL's text and values, not that Postgres accepts it."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from psycopg import sql

from firmfinds.accounts.briefs import PostgresBriefs
from firmfinds.accounts.prep_packs import PostgresPacks
from firmfinds.accounts.saved_items import COMPANIES, JOBS, PostgresSaved
from firmfinds.accounts.settings import PostgresSettings
from firmfinds.accounts.usage import Person, PostgresStore

ME = "account-me"
SAVED_AT = datetime(2026, 11, 1, tzinfo=UTC)
SCHEMA = Path("db/schema.sql")


class RecordingDatabase:
    """Stands in for PostgresStore: remembers each query and answers with no rows, or with
    one row of `answer` when given."""

    def __init__(self, answer: tuple | None = None):
        self.queries: list[tuple[str, tuple]] = []
        self.answer = answer

    def run(self, query, values: tuple) -> list[tuple]:
        text = query.as_string() if isinstance(query, sql.Composable) else query
        self.queries.append((text, values))
        return [self.answer] if self.answer else []


def values_by_column(query: str, values: tuple) -> list[tuple[str, object]]:
    """Which value each `column = %s` in the query receives, by counting placeholders."""
    pairs = []
    for match in re.finditer(r"%s", query):
        column = re.search(r"\"?(\w+)\"?\s*(?:=|>)\s*$", query[: match.start()])
        position = query[: match.start()].count("%s")
        pairs.append((column.group(1) if column else "", values[position]))
    return pairs


def assert_only_this_account(query: str, values: tuple) -> None:
    """A query that reads, changes or deletes rows filters them by this account's id, in
    every WHERE clause, with nothing that could widen it."""
    assert " WHERE " in query, query
    for clause in re.split(r"\bWHERE\b", query)[1:]:
        assert re.match(r'\s*"?user_id"?\s*=\s*%s', clause), f"not limited to the account: {query}"
    assert not re.search(r"\bOR\b", query), f"an OR could widen it: {query}"
    owners = [value for column, value in values_by_column(query, values) if column == "user_id"]
    assert owners and all(owner == ME for owner in owners), query


READS_AND_DELETES = {
    "open a brief": lambda db: PostgresBriefs(db).get(ME, 7),
    "list briefs": lambda db: PostgresBriefs(db).recent(ME),
    "latest brief on a company": lambda db: PostgresBriefs(db).latest(ME, "Acme"),
    "briefs for Ask": lambda db: PostgresBriefs(db).everything(ME),
    "delete a brief": lambda db: PostgresBriefs(db).delete(ME, 7),
    "delete all briefs": lambda db: PostgresBriefs(db).delete_all(ME),
    "read settings": lambda db: PostgresSettings(db).get(ME),
    "list saved jobs": lambda db: PostgresSaved(db, JOBS).list(ME),
    "delete a saved job": lambda db: PostgresSaved(db, JOBS).delete(ME, 7),
    "delete all saved jobs": lambda db: PostgresSaved(db, JOBS).delete_all(ME),
    "delete all saved companies": lambda db: PostgresSaved(db, COMPANIES).delete_all(ME),
    "list saved companies": lambda db: PostgresSaved(db, COMPANIES).list(ME),
    "delete a saved company": lambda db: PostgresSaved(db, COMPANIES).delete(ME, 7),
    "list prep packs": lambda db: PostgresPacks(db).recent(ME),
    "open a prep pack": lambda db: PostgresPacks(db).get(ME, 7),
    "delete a prep pack": lambda db: PostgresPacks(db).delete(ME, 7),
    "delete all prep packs": lambda db: PostgresPacks(db).delete_all(ME),
}


@pytest.mark.parametrize("action", READS_AND_DELETES.values(), ids=READS_AND_DELETES.keys())
def test_every_read_and_delete_is_limited_to_the_account_asking(action):
    database = RecordingDatabase()

    action(database)

    assert database.queries
    for query, values in database.queries:
        assert_only_this_account(query, values)


def test_opening_or_deleting_by_id_needs_both_the_account_and_the_id():
    for action in (
        lambda db: PostgresBriefs(db).get(ME, 7),
        lambda db: PostgresBriefs(db).delete(ME, 7),
        lambda db: PostgresSaved(db, JOBS).delete(ME, 7),
    ):
        database = RecordingDatabase()
        action(database)
        [(query, values)] = database.queries
        assert ("id", 7) in values_by_column(query, values)


def test_saving_a_brief_writes_it_under_the_account_and_trims_only_that_accounts_list():
    database = RecordingDatabase()

    PostgresBriefs(database).save(ME, "Acme", {"markdown": "# Acme"})

    (insert, insert_values), (trim, trim_values) = database.queries
    assert insert.startswith("INSERT INTO saved_briefs (user_id,") and insert_values[0] == ME
    assert "ON CONFLICT (user_id, lower(company))" in insert  # never another account's row
    assert_only_this_account(trim, trim_values)


@pytest.mark.parametrize(
    "kind, item",
    [
        (JOBS, {"title": "Analyst", "company": "", "location": "", "url": "https://a.example"}),
        (COMPANIES, {"name": "Acme", "website": "", "research_website": "", "does": ""}),
    ],
    ids=["a job", "a company"],
)
def test_saving_an_item_writes_it_under_the_account_and_trims_only_that_accounts_list(kind, item):
    item = {name: item.get(name, "") for name in kind.fields} | {"card": {}}
    row = (1, *(item[name] for name in kind.fields), SAVED_AT)
    database = RecordingDatabase(answer=row)

    PostgresSaved(database, kind).save(ME, item)

    (insert, insert_values), (trim, trim_values) = database.queries
    assert insert.startswith(f'INSERT INTO "{kind.table}" (user_id,') and insert_values[0] == ME
    assert "ON CONFLICT (user_id," in insert
    assert_only_this_account(trim, trim_values)


def test_a_saved_prep_pack_belongs_to_the_account_and_only_its_own_old_packs_are_removed():
    database = RecordingDatabase(answer=(7,))
    pack = {"company": "Acme", "role": "Intern", "markdown": "# Intern at Acme"}

    assert PostgresPacks(database).save(ME, "https://jobs.example/1", pack, SAVED_AT) == 7

    (insert, insert_values), (trim, trim_values) = database.queries
    assert insert.startswith("INSERT INTO prep_packs (user_id,") and insert_values[0] == ME
    assert "ON CONFLICT (user_id, job_key)" in insert
    assert_only_this_account(trim, trim_values)
    assert "starred" not in insert + trim  # the star was removed (2026-11-17)


def test_saved_settings_belong_to_the_account_that_saved_them():
    database = RecordingDatabase()

    PostgresSettings(database).save(ME, {"theme": "dark"})

    [(query, values)] = database.queries
    assert query.startswith("INSERT INTO user_settings (user_id,") and values[0] == ME
    assert "ON CONFLICT (user_id)" in query


# ----- Deleting an account -----


def tables_holding_an_account() -> set[str]:
    """Every table in db/schema.sql with a user_id column, so a table added later can't be
    forgotten."""
    tables = re.findall(r"create table if not exists (\w+) \((.*?)\n\);", SCHEMA.read_text(), re.S)
    return {name for name, columns in tables if re.search(r"^\s*user_id\b", columns, re.M)}


def test_the_schema_is_read_correctly():
    assert {
        "usage_events",
        "saved_briefs",
        "saved_jobs",
        "saved_companies",
        "user_settings",
        "prep_packs",
    } <= tables_holding_an_account()


def test_deleting_an_account_clears_every_table_that_holds_it_and_then_the_sign_in():
    database = RecordingDatabase()

    PostgresSettings(database).delete_account(ME)

    deleted = {}
    for query, values in database.queries:
        table = re.fullmatch(r"DELETE FROM ([\w.]+) WHERE (\w+) = %s", query)
        assert table, f"unexpected query: {query}"
        assert values == (ME,)
        deleted[table.group(1)] = table.group(2)
    assert {name for name in deleted if name != "auth.users"} == tables_holding_an_account()
    assert all(column == "user_id" for name, column in deleted.items() if name != "auth.users")
    assert deleted["auth.users"] == "id"
    # Last, so that if a step fails the account still exists and deleting can be tried again.
    assert database.queries[-1][0].startswith("DELETE FROM auth.users")


# ----- Uses -----


class RecordingUsage(PostgresStore):
    def __init__(self):
        super().__init__("postgresql://never-connected.invalid/none")
        self.database = RecordingDatabase(answer=(0,))

    def run(self, query, values):
        return self.database.run(query, values)


def test_an_accounts_uses_are_counted_by_its_id_and_a_guests_by_their_hash():
    store = RecordingUsage()

    store.database.answer = None
    store.starts_since(Person(user_id=ME), SAVED_AT, ("research",))
    store.starts_since(Person(guest_hash="guest-hash"), SAVED_AT, ("research",))

    (account_query, account_values), (guest_query, guest_values) = store.database.queries
    assert "user_id = %s" in account_query and account_values[0] == ME
    assert "guest_hash = %s" in guest_query and guest_values[0] == "guest-hash"


def test_the_guests_shared_pool_counts_only_guests():
    store = RecordingUsage()

    store.count_since(SAVED_AT, ("research",), guests_only=True)
    store.count_since(SAVED_AT, ("research",))

    (guests, _), (everyone, _) = store.database.queries
    assert "guest_hash IS NOT NULL" in guests
    assert "guest_hash" not in everyone


def test_the_sample_brief_is_given_under_the_account_once_and_never_over_its_own():
    database = RecordingDatabase()

    PostgresBriefs(database).give_once(ME, "AMD", {"markdown": "# AMD"}, SAVED_AT)

    (give, give_values), (trim, trim_values) = database.queries
    assert give.startswith("WITH given AS (INSERT INTO sample_brief_given (user_id) VALUES (%s)")
    assert "ON CONFLICT (user_id) DO NOTHING RETURNING user_id" in give  # once per account
    assert "SELECT user_id, %s, %s, %s FROM given" in give  # only the account just given it
    assert give.endswith("ON CONFLICT (user_id, lower(company)) DO NOTHING")
    assert give_values[0] == ME
    assert_only_this_account(trim, trim_values)
