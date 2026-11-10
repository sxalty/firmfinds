"""Lists a person keeps from the app's results: Saved jobs and Saved companies.

"Save job" on a Find jobs card keeps the job and its own page (2026-10-31); "Save" on
a Find companies card keeps the company, its website and what the card said, to research
later or download as a spreadsheet (2026-10-31). Both work the same way: signed in, items
are kept with the account in their own table (db/schema.sql); guests' stay in their
browser (app.js). An item is identified by some of its fields (a job by its page, a
company by its name and website), so saving it again keeps one, moved to the top. Each
account keeps its newest MAX_SAVED.
"""

import json
import string
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlparse

from psycopg import sql
from psycopg.types.json import Jsonb

from firmfinds.accounts.usage import PostgresStore

MAX_SAVED = 100
MAX_TEXT = 200
MAX_URL = 2000
MAX_CARD = 20_000  # characters of a saved card's JSON; real cards are 1–3 thousand
ADDRESS_CHARACTERS = set(string.ascii_letters + string.digits + ".-")


@dataclass(frozen=True)
class SavedKind:
    """One kind of saved item. Table and column names are fixed here, never sent by the
    page, and still go into SQL quoted as identifiers (PostgresSaved)."""

    table: str
    fields: tuple[str, ...]  # text columns, as the page gets them; "card" is JSON
    identity: tuple[str, ...]  # the fields that make two items the same one


JOBS = SavedKind("saved_jobs", ("title", "company", "location", "url", "card"), ("url",))
COMPANIES = SavedKind(
    "saved_companies",
    ("name", "website", "research_website", "does", "location", "employees", "search", "card"),
    ("name", "website"),
)


class BadSaved(ValueError):
    """A saved item the page shouldn't have sent."""


def trimmed(text: str) -> str:
    return text.strip()[:MAX_TEXT]


def web_address(url: str, problem: str, required: bool = True) -> str:
    """The address if it's a well-formed https one, or "" when it may be left out. Only
    https links are shown anywhere (pentest, 2026-10-31)."""
    url = url.strip()
    if not url and not required:
        return ""
    address = urlparse(url)
    if address.scheme != "https" or not address.netloc or len(url) > MAX_URL:
        raise BadSaved(problem)
    return url


def with_https(site: str) -> str:
    """Find companies gives a checked website as "capmation.com"; stored as a full address."""
    site = site.strip()
    return f"https://{site}" if "." in site and set(site) <= ADDRESS_CHARACTERS else site


def clean_card(card: dict) -> dict:
    """The card exactly as Find jobs or Find companies sent it, so the Saved page can draw
    the same card again (2026-10-31: "Only save the exact card"). The page draws it
    as text, never as HTML, and its links only if they're https."""
    if len(json.dumps(card)) > MAX_CARD:
        raise BadSaved("That card is too large to save.")
    return card


def clean_job(sent: dict) -> dict:
    """The job as stored: a title and the job's page are required; text is trimmed."""
    if not sent.get("title", "").strip():
        raise BadSaved("A saved job needs its title.")
    return {
        "title": trimmed(sent["title"]),
        "company": trimmed(sent.get("company", "")),
        "location": trimmed(sent.get("location", "")),
        "url": web_address(sent.get("url", ""), "A saved job needs the web address of its page."),
        "card": clean_card(sent.get("card") or {}),
    }


def clean_company(sent: dict[str, Any]) -> dict:
    """The company as stored: a name is required; its websites are https or left out
    (Find companies shows some companies whose website it couldn't confirm)."""
    if not sent.get("name", "").strip():
        raise BadSaved("A saved company needs its name.")
    bad_site = "A saved company's website must be a full https:// address."
    texts = (name for name in COMPANIES.fields if name != "card")
    return (
        {name: trimmed(sent.get(name, "")) for name in texts}
        | {
            site: web_address(with_https(sent.get(site, "")), bad_site, required=False)
            for site in ("website", "research_website")
        }
        | {"card": clean_card(sent.get("card") or {})}
    )


class SavedStore(Protocol):
    def list(self, user_id: str) -> list[dict]: ...
    def save(self, user_id: str, item: dict) -> dict: ...
    def delete(self, user_id: str, item_id: int) -> bool: ...
    def delete_all(self, user_id: str) -> None: ...


def shown(kind: SavedKind, row: dict) -> dict:
    """What the page gets: never the account's id."""
    return (
        {"id": row["id"]}
        | {name: row[name] for name in kind.fields}
        | {"saved_at": row["saved_at"].isoformat()}
    )


@dataclass
class MemorySaved:
    """Saved items in memory, gone when the server stops (local runs and tests)."""

    kind: SavedKind
    rows: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    next_id: int = 1

    def mine(self, user_id: str) -> list[dict]:
        """The account's rows, newest first (call with the lock held)."""
        own = (row for row in self.rows if row["user_id"] == user_id)
        return sorted(own, key=lambda row: row["saved_at"], reverse=True)

    def list(self, user_id: str) -> list[dict]:
        with self.lock:
            return [shown(self.kind, row) for row in self.mine(user_id)]

    def save(self, user_id: str, item: dict) -> dict:
        same = {name: item[name] for name in self.kind.identity}
        with self.lock:
            self.rows = [
                row
                for row in self.rows
                if not (row["user_id"] == user_id and all(row[k] == v for k, v in same.items()))
            ]
            row = item | {"id": self.next_id, "user_id": user_id, "saved_at": datetime.now(UTC)}
            self.next_id += 1
            self.rows.append(row)
            dropped = {old["id"] for old in self.mine(user_id)[MAX_SAVED:]}
            self.rows = [old for old in self.rows if old["id"] not in dropped]
        return shown(self.kind, row)

    def delete(self, user_id: str, item_id: int) -> bool:
        with self.lock:
            before = len(self.rows)
            self.rows = [
                row for row in self.rows if not (row["user_id"] == user_id and row["id"] == item_id)
            ]
            return len(self.rows) < before

    def delete_all(self, user_id: str) -> None:
        with self.lock:
            self.rows = [row for row in self.rows if row["user_id"] != user_id]


def names(columns: tuple[str, ...]) -> sql.Composed:
    """Column names, quoted by psycopg as identifiers, never pasted in as text."""
    return sql.SQL(", ").join(sql.Identifier(name) for name in columns)


class PostgresSaved:
    """Saved items in the kind's table. Every query names the account, so one person can
    never see or remove another's."""

    def __init__(self, store: PostgresStore, kind: SavedKind):
        self.store = store
        self.kind = kind
        self.columns = ("id", *kind.fields, "saved_at")
        self.table = sql.Identifier(kind.table)

    def row(self, values: tuple) -> dict:
        return shown(self.kind, dict(zip(self.columns, values, strict=True)))

    def list(self, user_id: str) -> list[dict]:
        query = sql.SQL(
            "SELECT {columns} FROM {table} WHERE user_id = %s ORDER BY saved_at DESC"
        ).format(columns=names(self.columns), table=self.table)
        return [self.row(row) for row in self.store.run(query, (user_id,))]

    def save(self, user_id: str, item: dict) -> dict:
        fields = self.kind.fields
        insert = sql.SQL(
            "INSERT INTO {table} (user_id, {fields}) VALUES (%s, {values})"
            " ON CONFLICT (user_id, {identity}) DO UPDATE SET {updated}, saved_at = now()"
            " RETURNING {columns}"
        ).format(
            table=self.table,
            fields=names(fields),
            values=sql.SQL(", ").join(sql.Placeholder() for _ in fields),
            identity=names(self.kind.identity),
            updated=sql.SQL(", ").join(
                sql.SQL("{name} = excluded.{name}").format(name=sql.Identifier(name))
                for name in fields
            ),
            columns=names(self.columns),
        )
        values = (Jsonb(item[name]) if name == "card" else item[name] for name in fields)
        rows = self.store.run(insert, (user_id, *values))
        keep_newest = sql.SQL(
            "DELETE FROM {table} WHERE user_id = %s AND id NOT IN"
            " (SELECT id FROM {table} WHERE user_id = %s ORDER BY saved_at DESC LIMIT %s)"
        ).format(table=self.table)
        self.store.run(keep_newest, (user_id, user_id, MAX_SAVED))
        return self.row(rows[0])

    def delete(self, user_id: str, item_id: int) -> bool:
        query = sql.SQL("DELETE FROM {table} WHERE user_id = %s AND id = %s RETURNING id")
        return bool(self.store.run(query.format(table=self.table), (user_id, item_id)))

    def delete_all(self, user_id: str) -> None:
        query = sql.SQL("DELETE FROM {table} WHERE user_id = %s").format(table=self.table)
        self.store.run(query, (user_id,))


def saved_for(usage_store: object, kind: SavedKind) -> SavedStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresSaved(usage_store, kind)
    return MemorySaved(kind)
