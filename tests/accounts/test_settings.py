"""A reader's settings (accounts/settings.py)."""

import pytest

from firmfinds.accounts.settings import DEFAULTS, BadSettings, MemorySettings, clean_settings


def test_missing_settings_get_their_defaults():
    assert clean_settings({"theme": "dark"}) == DEFAULTS | {"theme": "dark"}
    assert DEFAULTS == {
        "theme": "system",
        "text_size": "normal",
        "contrast": "standard",
        "motion": "system",
        "previews": "on",
        "source_links": "new_tab",
        "copy_format": "plain",
    }  # font, spacing and save_briefs are gone


@pytest.mark.parametrize(
    "sent",
    [
        {"theme": "neon"},
        {"text_size": "huge"},
        {"copy_format": "pdf"},
        {"save_briefs": False},
        {"admin": True},
    ],
)
def test_unknown_settings_and_values_are_refused(sent):
    with pytest.raises(BadSettings):
        clean_settings(sent)


def test_removed_settings_are_dropped_not_refused():
    """A browser or account from before 2026-11-18 may still send or hold a font and
    spacing; saving must not fail over them, and they never come back."""
    assert clean_settings({"theme": "dark", "font": "lato", "spacing": "compact"}) == (
        DEFAULTS | {"theme": "dark"}
    )
    store = MemorySettings()
    store.rows["user-1"] = {"theme": "dark", "font": "lato", "spacing": "compact"}
    assert store.get("user-1") == DEFAULTS | {"theme": "dark"}
