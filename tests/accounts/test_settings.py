"""A reader's settings (accounts/settings.py)."""

import pytest

from firmfinds.accounts.settings import DEFAULTS, BadSettings, clean_settings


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
    }


@pytest.mark.parametrize("sent", [{"theme": "neon"}, {"text_size": "huge"}, {"copy_format": "pdf"}])
def test_values_a_setting_does_not_offer_are_refused(sent):
    with pytest.raises(BadSettings):
        clean_settings(sent)


def test_names_that_are_not_settings_are_never_saved():
    """Saving doesn't fail over them: a browser may hold names no setting uses."""
    sent = {"theme": "dark", "admin": True, "font": "lato"}
    assert clean_settings(sent) == DEFAULTS | {"theme": "dark"}
