"""Reading limits from the environment, and saying waits in words."""

import pytest

from firmfinds.accounts.limits import HOUR, in_words, int_setting


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    monkeypatch.delenv("USES_PER_HOUR_GUEST", raising=False)


def test_settings_must_be_whole_numbers(monkeypatch):
    monkeypatch.setenv("USES_PER_HOUR_GUEST", "three")

    with pytest.raises(ValueError, match="USES_PER_HOUR_GUEST must be a whole number"):
        int_setting("USES_PER_HOUR_GUEST", 3)
    assert int_setting("NOT_SET_ANYWHERE", 7) == 7


def test_waits_are_in_words():
    assert in_words(20) == "1 minute"
    assert in_words(25 * 60) == "25 minutes"
    assert in_words(5.4 * HOUR) == "about 5 hours"


def test_one_is_the_smallest_allowed_setting(monkeypatch):
    monkeypatch.setenv("USES_PER_HOUR_GUEST", "1")

    assert int_setting("USES_PER_HOUR_GUEST", 3) == 1


def test_an_hour_and_a_half_is_said_as_about_2_hours():
    assert in_words(90 * 60) == "about 2 hours"
