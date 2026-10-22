"""App-wide limits kept in memory (website lookups), with a fake clock."""

import pytest

from firmfinds.accounts.limits import HOUR, UsageLimits, in_words, int_setting


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    monkeypatch.setattr("firmfinds.accounts.limits.load_dotenv", lambda: None)
    monkeypatch.delenv("LOOKUPS_PER_HOUR", raising=False)


def test_lookups_are_limited_for_everyone_and_free_up_as_the_hour_rolls_on(monkeypatch):
    monkeypatch.setenv("LOOKUPS_PER_HOUR", "2")
    clock = Clock()
    limits = UsageLimits(clock=clock)
    assert limits.try_start("website") is None
    clock.now += 20 * 60
    assert limits.try_start("website") is None

    refusal = limits.try_start("website")

    assert refusal.startswith("The app allows 2 website lookups an hour")
    assert refusal.endswith("try again in 40 minutes.")
    clock.now += 40 * 60
    assert limits.try_start("website") is None
    assert limits.try_start("research") is None  # other actions aren't limited here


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
