"""A reader's settings (accounts/settings.py)."""

import pytest

from firmfinds.accounts.settings import DEFAULTS, BadSettings, clean_settings


def test_missing_settings_get_their_defaults():
    assert clean_settings({"theme": "dark"}) == DEFAULTS | {"theme": "dark"}
    assert DEFAULTS["font"] == "atkinson" and "save_briefs" not in DEFAULTS  # dropped


@pytest.mark.parametrize(
    "sent",
    [{"theme": "neon"}, {"font": "comic-sans"}, {"save_briefs": False}, {"admin": True}],
)
def test_unknown_settings_and_values_are_refused(sent):
    with pytest.raises(BadSettings):
        clean_settings(sent)
