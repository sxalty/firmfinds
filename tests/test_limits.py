"""Usage limits for the public link, with a fake clock (no waiting)."""

import pytest

from company_brief.limits import HOUR, UsageLimits, in_words


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    monkeypatch.setattr("company_brief.limits.load_dotenv", lambda: None)
    for setting in ("BRIEFS_PER_HOUR", "BRIEFS_PER_DAY", "BRIEFS_PER_VISITOR_PER_DAY"):
        monkeypatch.delenv(setting, raising=False)


def test_a_visitor_gets_three_briefs_a_day_then_a_plain_message(clock):
    limits = UsageLimits(clock=clock)

    assert [limits.try_start("research", "1.2.3.4") for _ in range(3)] == [None] * 3
    refusal = limits.try_start("research", "1.2.3.4")

    assert refusal == (
        "You've used today's 3 briefs (each visitor gets 3 a day). Try again in about 24 hours."
    )
    assert limits.try_start("research", "5.6.7.8") is None  # others aren't affected


def test_the_hourly_limit_is_shared_and_frees_up_as_the_hour_rolls_on(clock):
    limits = UsageLimits(clock=clock)
    for visitor in ("a", "b", "c", "d"):
        assert limits.try_start("research", visitor) is None
        clock.now += 10 * 60

    refusal = limits.try_start("research", "e")

    assert refusal.startswith("The app allows 4 briefs an hour for everyone together")
    assert refusal.endswith("Try again in 20 minutes.")
    clock.now += 20 * 60
    assert limits.try_start("research", "e") is None


def test_the_daily_limit_holds_across_hours(clock):
    limits = UsageLimits(clock=clock)
    started = 0
    for hour in range(5):
        for visitor in range(4):
            if limits.try_start("research", f"{hour}-{visitor}") is None:
                started += 1
        clock.now += HOUR

    assert started == 10


def test_a_refused_try_uses_nothing_up(clock, monkeypatch):
    monkeypatch.setenv("BRIEFS_PER_HOUR", "1")
    limits = UsageLimits(clock=clock)
    limits.try_start("research", "a")
    for _ in range(5):
        limits.try_start("research", "b")  # refused by the hourly limit

    clock.now += HOUR
    assert limits.try_start("research", "b") is None  # b's daily 3 weren't used up


def test_limits_are_changed_in_the_environment_and_checked(clock, monkeypatch):
    monkeypatch.setenv("BRIEFS_PER_DAY", "2")
    limits = UsageLimits(clock=clock)
    assert [limits.try_start("research", str(n)) for n in range(3)][2].startswith(
        "The app allows 2 briefs a day"
    )

    monkeypatch.setenv("BRIEFS_PER_DAY", "ten")
    with pytest.raises(ValueError, match="BRIEFS_PER_DAY must be a whole number"):
        UsageLimits()


def test_waits_are_in_words():
    assert in_words(20) == "1 minute"
    assert in_words(25 * 60) == "25 minutes"
    assert in_words(5.4 * HOUR) == "about 5 hours"
