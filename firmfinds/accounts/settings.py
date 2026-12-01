"""A reader's settings (2026-10-30): how pages look.

Appearance (theme, text size, contrast), motion, and how prep sheets behave (source
previews, where sources open, what Copy text copies; 2026-11-18: "too empty"). Font
and spacing choices were removed, 2026-11-18; a "Save my briefs" switch was planned
and dropped, 2026-10-30. Signed in, they're
kept with the account (the user_settings table, db/schema.sql), so every device matches;
the page also keeps a copy in the browser to look right before it hears from the server.
Guests' settings stay in their browser only.

Deleting an account removes its prep sheets, company research, settings, uses, and the
sign-in itself.
"""

import json
import threading
from dataclasses import dataclass, field
from typing import Protocol

from firmfinds.accounts.usage import PostgresStore

CHOICES = {
    "theme": ("system", "light", "dark"),
    "text_size": ("normal", "larger", "largest"),
    "contrast": ("standard", "more"),
    "motion": ("system", "reduce"),
    "previews": ("on", "off"),
    "source_links": ("new_tab", "same_tab"),
    "copy_format": ("plain", "markdown"),
}
DEFAULTS = {name: options[0] for name, options in CHOICES.items()}
# Settings that existed once (the owner removed them, 2026-11-18). Accounts and browsers may still
# hold them, so they're dropped quietly instead of refused.
RETIRED = ("font", "spacing")


def without_retired(settings: dict) -> dict:
    return {name: value for name, value in settings.items() if name not in RETIRED}


class BadSettings(ValueError):
    """Settings the page shouldn't have sent."""


def clean_settings(sent: dict) -> dict:
    """Only known settings with allowed values; anything missing keeps its default."""
    settings = dict(DEFAULTS)
    for name, value in without_retired(sent).items():
        if name in CHOICES:
            if value not in CHOICES[name]:
                raise BadSettings(f"{name} can't be {value!r}.")
            settings[name] = value
        else:
            raise BadSettings(f"There's no setting called {name!r}.")
    return settings


class SettingsStore(Protocol):
    def get(self, user_id: str) -> dict: ...
    def save(self, user_id: str, settings: dict) -> None: ...
    def delete_account(self, user_id: str) -> None: ...


@dataclass
class MemorySettings:
    """Settings in memory (local runs and tests). Deleting an account here only forgets
    its settings: the memory stores for briefs and uses are cleared by their owners."""

    rows: dict[str, dict] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    deleted: list[str] = field(default_factory=list)

    def get(self, user_id: str) -> dict:
        with self.lock:
            return dict(DEFAULTS) | without_retired(self.rows.get(user_id, {}))

    def save(self, user_id: str, settings: dict) -> None:
        with self.lock:
            self.rows[user_id] = dict(settings)

    def delete_account(self, user_id: str) -> None:
        with self.lock:
            self.rows.pop(user_id, None)
            self.deleted.append(user_id)


class PostgresSettings:
    """Settings in the user_settings table, read and written as the account (row-level
    security). Deleting the account also needs the owner: usage_events and auth.users."""

    def __init__(self, store: PostgresStore):
        self.store = store

    def get(self, user_id: str) -> dict:
        rows = self.store.run_as(
            user_id, "SELECT settings FROM user_settings WHERE user_id = %s", (user_id,)
        )
        return dict(DEFAULTS) | without_retired(rows[0][0] if rows else {})

    def save(self, user_id: str, settings: dict) -> None:
        self.store.run_as(
            user_id,
            "INSERT INTO user_settings (user_id, settings) VALUES (%s, %s)"
            " ON CONFLICT (user_id) DO UPDATE SET settings = excluded.settings,"
            " updated_at = now()",
            (user_id, json.dumps(settings)),
        )

    def delete_account(self, user_id: str) -> None:
        """Everything kept about the account, then the sign-in itself. Uses, briefs, prep
        sheets and settings also go with the sign-in (on delete cascade); they're deleted
        first anyway, in case a table was ever made without that rule. So do the rows the
        old site's tools kept (saved jobs and companies, past searches; on the
        archive/old-tools branch since 2026-11-17), whose tables all have that rule."""
        self.store.run("DELETE FROM usage_events WHERE user_id = %s", (user_id,))
        self.store.run_as(user_id, "DELETE FROM saved_briefs WHERE user_id = %s", (user_id,))
        self.store.run_as(user_id, "DELETE FROM prep_packs WHERE user_id = %s", (user_id,))
        self.store.run_as(user_id, "DELETE FROM user_settings WHERE user_id = %s", (user_id,))
        self.store.run("DELETE FROM auth.users WHERE id = %s", (user_id,))


def settings_for(usage_store: object) -> SettingsStore:
    """The database when the usage counts are in it, else memory."""
    if isinstance(usage_store, PostgresStore):
        return PostgresSettings(usage_store)
    return MemorySettings()
